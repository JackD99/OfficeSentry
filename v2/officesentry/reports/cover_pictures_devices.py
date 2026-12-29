"""Cover pictures for the reports on computers, Azure and Microsoft's notices. ``cover_pictures`` says what a picture
is: it leaves the top 115 mm clear, and has one bright colour for what the headline is about. The foot of a cover
(from about 255 mm) hides what's drawn there, so what a picture counts is above it.
"""

from __future__ import annotations

import math

from .branding import mix
from .cover_pictures import BRIGHT, GLOW, Ink, _box, _svg

GOLD = "#a87f24"  # lines on something bright


def _spread(total: int, lit: int) -> set[int]:
    """Which of them are the bright ones: spread about, and the same ones every time."""
    lit = max(0, min(lit, total))
    return set(sorted(range(total), key=lambda i: ((i * i * 37 + i * 53 + 11) % 97, i))[:lit])


def _grid(total: int, wide: int) -> list[tuple[int, int]]:
    """(row, column) for each, the last row filled from the left."""
    return [divmod(i, wide) for i in range(total)]


def _fit(total: int, ratio: float, most: int) -> tuple[int, int, float]:
    """How many to draw, how many across, and how wide each is, to fill the picture. ``ratio`` is height to width."""
    n = max(1, min(total, most))
    best = max(range(1, n + 1), key=lambda c: min(186 / c, 128 / (math.ceil(n / c) * ratio)))
    return n, best, min(186 / best, 128 / (math.ceil(n / best) * ratio), 62)


def small_laptops(ink: Ink, total: int, lit: int) -> str:
    """One laptop for each there is, up to sixty, with the ones the headline is about in the light."""
    if total > 60:
        total, lit = 60, max(round(lit * 60 / total), bool(lit))
    n, wide, w = _fit(total, 0.78, 60)
    on, out, left = _spread(n, lit), "", 105 - wide * w / 2
    for i, (r, c) in enumerate(_grid(n, wide)):
        x, y = left + c * w + w * 0.12, 122 + r * w * 0.78
        frame, screen = (BRIGHT, GLOW) if i in on else (ink.light, ink.base)
        out += _box(x, y, w * 0.76, w * 0.48, frame, w * 0.04)
        out += _box(x + w * 0.04, y + w * 0.04, w * 0.68, w * 0.4, screen, w * 0.015)
        out += f'<path d="M{x - w * 0.07:.1f} {y + w * 0.5:.1f}h{w * 0.9:.1f}l{w * 0.04:.1f} {w * 0.07:.1f}h-{w * 0.98:.1f}z" fill="{frame}"/>'  # noqa: E501
    return _svg(out)


def umbrellas(ink: Ink, bare: int) -> str:
    """People in the rain, all with an umbrella but that many of them, up to eighteen."""
    out, n = "", 18
    without = _spread(n, bare)
    for i in range(90):
        x, y = (i * i * 13 + i * 47) % 211, 117 + (i * i * 7 + i * 29) % 139
        out += f'<path d="M{x} {y}l-2.500 7" stroke="{ink.light}" stroke-width="0.8" stroke-linecap="round"/>'
    for i, (r, c) in enumerate(_grid(n, 6)):
        x, y = 20 + c * 33 + (8 if r % 2 else 0) - 3, 136 + r * 45
        if i in without:
            shade = BRIGHT
        else:
            shade = mix(ink.deep, "#000000", 0.25)
            top = (ink.light, ink.mid, mix(ink.light, "#ffffff", 0.15))[(r + c) % 3]
            out += _box(x - 0.6, y - 1, 1.2, 24, mix(ink.deep, "#000000", 0.1))
            out += (
                f'<path d="M{x - 15} {y}a15 15 0 0 1 30 0q-3.750 -3 -7.500 0q-3.750 -3 -7.500 0q-3.750 -3 -7.500 0'
                f'q-3.750 -3 -7.500 0z" fill="{top}"/>'
            )
        out += f'<circle cx="{x}" cy="{y + 10}" r="4.6" fill="{shade}"/>'
        out += f'<path d="M{x - 8} {y + 31}v-7q0 -8 8 -8t8 8v7z" fill="{shade}"/>'
    return _svg(out)


def app_icons(ink: Ink, total: int, lit: int) -> str:
    """A screen of apps, one for each up to thirty, with those the headline is about in the light."""
    n, wide, w = _fit(total, 1, 30)
    on, out, left = _spread(n, lit), "", 105 - wide * w / 2
    for i, (r, c) in enumerate(_grid(n, wide)):
        x, y, s = left + c * w + w * 0.12, 122 + r * w, w * 0.76
        back, mark = (BRIGHT, GOLD) if i in on else ((ink.light, ink.mid)[(r + c) % 2], ink.deep)
        out += _box(x, y, s, s, back, s * 0.22)
        if i in on:  # a hand on somebody else's mouse
            out += f'<path d="M{x + s * 0.36:.1f} {y + s * 0.24:.1f}v{s * 0.46:.1f}l{s * 0.11:.1f} -{s * 0.1:.1f}l{s * 0.08:.1f} {s * 0.17:.1f}l{s * 0.09:.1f} -{s * 0.04:.1f}l-{s * 0.08:.1f} -{s * 0.17:.1f}h{s * 0.15:.1f}z" fill="{mark}"/>'  # noqa: E501
        elif i % 3 == 0:
            out += f'<circle cx="{x + s / 2:.1f}" cy="{y + s / 2:.1f}" r="{s * 0.2:.1f}" fill="{mark}"/>'
        elif i % 3 == 1:
            out += _box(x + s * 0.28, y + s * 0.3, s * 0.44, s * 0.4, mark, s * 0.05)
        else:
            for k in range(3):
                out += _box(x + s * 0.26, y + s * (0.3 + k * 0.16), s * (0.48 - k * 0.1), s * 0.08, mark, 0.6)
    return _svg(out)


def wall(ink: Ink, share: float) -> str:
    """A brick wall with holes in it: that share of the bricks are the bright ones, which a few updates put back."""
    rows, out, k = 11, "", 0
    bricks = [(r, c) for r in range(rows) for c in range(8)]
    lit = _spread(len(bricks), round(len(bricks) * max(0.0, min(share, 1.0))))
    out += _box(0, 119, 210, 178, ink.deep)
    for i, (r, c) in enumerate(bricks):
        x, y = -14 + c * 30 + (14 if r % 2 else 0), 121 + r * 12.6
        k = (r * 5 + c * 3) % 4
        shade = (BRIGHT, "#e6a624", GLOW, "#eeb02c")[k] if i in lit else (ink.light, ink.mid, ink.base, ink.mid)[k]
        out += _box(x, y, 28.4, 11, shade, 0.8)
    return _svg(out)


def boxes(ink: Ink, total: int, lit: int) -> str:
    """New computers still in their boxes: one box for each, up to twenty-four, those never opened in the light."""
    n, wide, w = _fit(total, 0.82, 24)
    on, out, left = _spread(n, lit), "", 105 - wide * w / 2
    rows = math.ceil(n / wide)
    for i, (r, c) in enumerate(_grid(n, wide)):
        x, y, s, h = left + c * w + w * 0.04, 254 - (r + 1) * w * 0.82, w * 0.92, w * 0.76
        back, tape, line = (BRIGHT, GLOW, GOLD) if i in on else ((ink.light, ink.mid)[(r + c) % 2], ink.base, ink.deep)
        out += _box(x, y, s, h, back, w * 0.03) + _box(x + s * 0.42, y, s * 0.16, h * 0.42, tape)
        out += _box(x + s * 0.1, y + h * 0.66, s * 0.3, h * 0.06, line) + _box(
            x + s * 0.1, y + h * 0.78, s * 0.2, h * 0.06, line
        )
    return _svg(out + _box(0, 254, 210, 43, ink.deep)) if rows else _svg(out)


def binders(ink: Ink, total: int, lit: int) -> str:
    """Rule books on their shelves, one for each up to thirty-three, those nobody was given in the light."""
    n = max(1, min(total, 33))
    on, out = _spread(n, lit), ""
    rows = 1 if n <= 8 else 2 if n <= 20 else 3
    across = math.ceil(n / rows)
    w, tall = min(180 / across, 24), 128 / rows
    for i, (r, c) in enumerate(_grid(n, across)):
        h = tall * (0.72 + ((i * 5) % 4) * 0.045)
        x, y = 105 - across * w / 2 + c * w, 122 + (r + 1) * tall - 5 - h
        back, label = (
            (BRIGHT, "#fff3d0") if i in on else ((ink.light, ink.mid, mix(ink.light, ink.mid, 0.5))[i % 3], ink.base)
        )
        out += _box(x + w * 0.04, y, w * 0.92, h, back, 1) + _box(
            x + w * 0.24, y + h * 0.14, w * 0.52, h * 0.3, label, 0.6
        )
        out += f'<circle cx="{x + w / 2:.1f}" cy="{y + h * 0.8:.1f}" r="{w * 0.14:.1f}" fill="{ink.deep}"/>'
    for r in range(rows):
        out += _box(8, 122 + (r + 1) * tall - 5, 194, 3, ink.deep)
    return _svg(out)


def phones(ink: Ink, total: int, lit: int) -> str:
    """One phone for each that gets company email, up to forty-eight, those the headline is about in the light."""
    if total > 48:
        total, lit = 48, max(round(lit * 48 / total), bool(lit))
    n, wide, w = _fit(total, 1.7, 48)
    w = min(w, 50)
    on, out, left = _spread(n, lit), "", 105 - wide * w / 2
    for i, (r, c) in enumerate(_grid(n, wide)):
        x, y, s, h = left + c * w + w * 0.14, 122 + r * w * 1.7, w * 0.72, w * 1.46
        frame, screen, line = (BRIGHT, GLOW, GOLD) if i in on else (ink.light, ink.base, ink.light)
        out += _box(x, y, s, h, frame, w * 0.1) + _box(x + s * 0.08, y + h * 0.07, s * 0.84, h * 0.86, screen, w * 0.05)
        out += _box(
            x + s * 0.24,
            y + h * 0.36,
            s * 0.52,
            h * 0.2,
            "none",
            0.4,
            f' stroke="{line}" stroke-width="{w * 0.04:.1f}"',
        )
        out += (
            f'<path d="M{x + s * 0.24:.1f} {y + h * 0.36:.1f}l{s * 0.26:.1f} {h * 0.11:.1f}'
            f'l{s * 0.26:.1f} -{h * 0.11:.1f}"'
            f' fill="none" stroke="{line}" stroke-width="{w * 0.04:.1f}"/>'
        )
    return _svg(out)


def _cloud(x: float, y: float, w: float, fill: str) -> str:
    """A cloud ``w`` wide with its flat bottom at ``y``."""
    return (
        f'<g fill="{fill}"><circle cx="{x + w * 0.24:.1f}" cy="{y - w * 0.18:.1f}" r="{w * 0.18:.1f}"/>'
        f'<circle cx="{x + w * 0.5:.1f}" cy="{y - w * 0.32:.1f}" r="{w * 0.25:.1f}"/>'
        f'<circle cx="{x + w * 0.78:.1f}" cy="{y - w * 0.2:.1f}" r="{w * 0.2:.1f}"/></g>'
        + _box(x + w * 0.2, y - w * 0.2, w * 0.6, w * 0.2, fill)
    )


def clouds(ink: Ink, total: int, lit: int) -> str:
    """A cloud for each computer in the cloud, up to twelve, with a screen in it: the idle ones in the light."""
    n, wide, w = _fit(total, 0.72, 12)
    on, out, left = _spread(n, lit), "", 105 - wide * w / 2
    for i, (r, c) in enumerate(_grid(n, wide)):
        s = w * 0.86
        x, y = left + c * w + w * 0.07 + (w * 0.1 if r % 2 else -w * 0.05), 122 + (r + 0.92) * w * 0.72
        fill, screen, line = (BRIGHT, GLOW, GOLD) if i in on else (ink.light, ink.base, ink.deep)
        out += _cloud(x, y, s, fill) + _box(x + s * 0.33, y - s * 0.38, s * 0.36, s * 0.22, line, s * 0.02)
        out += _box(x + s * 0.35, y - s * 0.36, s * 0.32, s * 0.18, screen) + _box(
            x + s * 0.42, y - s * 0.13, s * 0.18, s * 0.03, line
        )
    return _svg(out)


def between(ink: Ink, state: str) -> str:
    """The office server and the cloud: joined by a bright line ("on"), with a gap in it ("off"), or the cloud alone
    ("cloud")."""
    dark, out = mix(ink.deep, "#000000", 0.15), ""
    if state == "cloud":
        for x, y, w in ((-8, 172, 46), (166, 160, 52), (152, 250, 58), (0, 252, 52)):
            out += _cloud(x, y, w, ink.mid)
        out += _cloud(32, 232, 146, BRIGHT)
        for i in range(5):  # people in it
            x = 63 + i * 21
            out += (
                f'<circle cx="{x}" cy="205" r="5.500" fill="#fff3d0"/>'
                f'<path d="M{x - 8.5} 224v-3q0 -9 8.500 -9t8.500 9v3z" fill="#fff3d0"/>'
            )
        return _svg(out)
    out += _box(16, 168, 56, 90, dark, 2)
    for r in range(5):
        out += (
            _box(21, 174 + r * 16, 46, 12, ink.mid, 1)
            + _box(25, 178 + r * 16, 22, 1.4, ink.light)
            + _box(25, 181.5 + r * 16, 14, 1.4, ink.light)
        )
        out += f'<circle cx="60" cy="{180 + r * 16}" r="1.8" fill="{BRIGHT if state == "on" else ink.deep}"/>'
    out += _cloud(112, 172, 88, ink.light)
    line = f'fill="none" stroke="{BRIGHT}" stroke-width="4" stroke-linecap="round"'
    if state == "on":
        out += f'<path d="M44 168V144Q44 132 56 132H92Q104 132 106 142" {line}/><path d="M99 137l8 7l5 -9" {line}/>'
        out += f'<path d="M156 176V212Q156 224 144 224H78" {line}/><path d="M87 216l-9 8l9 8" {line}/>'
    else:
        out += f'<path d="M78 224H98M156 176V198" {line}/>'
        out += f'<path d="M116 212l24 24m0 -24l-24 24" {line}/>'
    return _svg(out + _box(0, 258, 210, 39, ink.deep))


def tower(ink: Ink, lit: int) -> str:
    """An office block at night: that many windows lit, up to twenty."""
    out = _box(0, 150, 46, 147, mix(ink.base, ink.deep, 0.5)) + _box(164, 138, 46, 159, mix(ink.base, ink.deep, 0.5))
    out += _box(40, 120, 130, 177, ink.deep)
    order = _spread(30, min(lit, 20))
    for i, (r, c) in enumerate(_grid(30, 6)):
        x, y, on = 48 + c * 19.6, 128 + r * 25, i in order
        out += _box(x, y, 15, 18, GLOW if on else ink.mid, 0.8)
        if on:
            out += _box(x, y + 13, 15, 5, BRIGHT) + f'<circle cx="{x + 7.5:.1f}" cy="{y + 7}" r="2.7" fill="{GOLD}"/>'
            out += f'<path d="M{x + 2.6:.1f} {y + 18}v-3q0 -4.500 4.900 -4.500t4.900 4.500v3z" fill="{GOLD}"/>'
        else:
            out += _box(x + 7, y, 1, 18, ink.deep)
    return _svg(out)


def coins(ink: Ink, share: float) -> str:
    """A year's money in twelve piles, that share of each in the light."""
    out, share = "", max(0.0, min(share, 1.0))
    for i in range(12):
        x, n = 12 + i * 15.6, 20 + (i * 5) % 7
        top = round(n * share) or (1 if share else 0)
        for k in range(n):
            y, on = 256 - k * 4.7, k >= n - top
            shade = (BRIGHT if k % 2 else GLOW) if on else (ink.light if k % 2 else ink.mid)
            out += _box(x, y - 4.1, 13.6, 4.1, shade, 1.4)
    return _svg(out + _box(0, 256, 210, 41, ink.deep))


def racks(ink: Ink, total: int, lit: int) -> str:
    """A server cabinet for each server, up to twelve, with those the headline is about in the light."""
    n = max(1, min(total, 12))
    if total > 12:
        lit = max(round(lit * 12 / total), bool(lit))
    wide = n if n <= 6 else math.ceil(n / 2)
    rows = math.ceil(n / wide)
    w, h = min(186 / wide, 42), 132 / rows
    on, out, left = _spread(n, lit), _box(0, 254, 210, 43, ink.deep), 105 - wide * min(186 / wide, 42) / 2
    for i, (r, c) in enumerate(_grid(n, wide)):
        x, y, s, tall = left + c * w + w * 0.07, 122 + r * h, w * 0.86, h - 5
        case, unit, line = (BRIGHT, GLOW, GOLD) if i in on else (mix(ink.deep, "#000000", 0.2), ink.mid, ink.light)
        out += _box(x, y, s, tall, case, 1.5)
        for k in range(slots := 9 if rows == 1 else 5):
            step = (tall - 6) / slots
            top = y + 3 + k * step
            out += _box(x + s * 0.09, top, s * 0.82, step * 0.8, unit, 0.6)
            out += _box(x + s * 0.17, top + step * 0.33, s * 0.4, 1.2, line)
            out += f'<circle cx="{x + s * 0.8:.1f}" cy="{top + step * 0.4:.1f}" r="1.2" fill="{line}"/>'
    return _svg(out)


def calendar(ink: Ink, lit: int, together: bool = False) -> str:
    """A page of a calendar with that many days ringed: the days left, one after another, or dates about the month."""
    out = _box(18, 122, 174, 150, ink.light, 3) + _box(18, 122, 174, 16, ink.deep, 3)
    out += "".join(_box(44 + i * 40, 117, 3, 12, GLOW, 1.5) for i in range(4))
    on = set(range(min(lit, 35))) if together else _spread(35, min(lit, 14))
    for i, (r, c) in enumerate(_grid(35, 7)):
        x, y = 23 + c * 23.6, 143 + r * 21.6
        out += _box(x, y, 21.6, 19.6, BRIGHT if i in on else ink.base, 1)
        out += _box(x + 2.5, y + 3, 5, 1.8, GOLD if i in on else ink.light, 0.6)
        if i in on:
            out += (
                f'<circle cx="{x + 12.6:.1f}" cy="{y + 11.6:.1f}" r="4.400" fill="none" '
                f'stroke="{GOLD}" stroke-width="1.6"/>'
            )
    return _svg(out)


def lamps(ink: Ink, total: int, lit: int) -> str:
    """A board with a lamp for each service, up to twenty-four, those with a problem in the light."""
    n, wide, w = _fit(total, 0.86, 24)
    on, out, left = _spread(n, lit), "", 105 - wide * w / 2
    for i, (r, c) in enumerate(_grid(n, wide)):
        x, y, on_now = left + (c + 0.5) * w, 122 + (r + 0.46) * w * 0.86, i in on
        if on_now:
            for k in range(3):
                out += (
                    f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{w * (0.42 - k * 0.05):.1f}" '
                    f'fill="{mix(BRIGHT, ink.base, 0.8 - k * 0.2)}"/>'
                )
        out += f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{w * 0.27:.1f}" fill="{ink.deep}"/>'
        out += f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{w * 0.21:.1f}" fill="{GLOW if on_now else ink.light}"/>'
        out += (
            f'<circle cx="{x - w * 0.06:.1f}" cy="{y - w * 0.07:.1f}" r="{w * 0.05:.1f}" '
            f'fill="{"#fff6dd" if on_now else mix(ink.light, "#ffffff", 0.3)}"/>'
        )
    return _svg(out)


def notices(ink: Ink, lit: int) -> str:
    """A board of notices with that many of them rewritten, up to nine."""
    out, on = "", _spread(12, min(lit, 9))
    for i, (r, c) in enumerate(_grid(12, 4)):
        x, y, turn = 13 + c * 47, 124 + r * 45, (-4, 2, -1.5, 3)[(i + r) % 4]
        paper, line = (GLOW, GOLD) if i in on else (ink.light, ink.base)
        body = _box(x, y, 40, 40, paper, 1)
        for k, long in enumerate((26, 30, 22, 28)):
            body += _box(x + 5, y + 9 + k * 7, long, 2.2, line, 0.6)
        if i in on:
            body += f'<path d="M{x + 4} {y + 17.2}h32M{x + 4} {y + 24.2}h26" stroke="#8a4b00" stroke-width="1.2"/>'
        body += f'<circle cx="{x + 20}" cy="{y + 3}" r="2.200" fill="{ink.deep}"/>'
        out += f'<g transform="rotate({turn} {x + 20} {y + 20})">{body}</g>'
    return _svg(out)


def key_hooks(ink: Ink, lit: int) -> str:
    """A rack of keys, that many of them in the light, up to twelve."""
    on, out = _spread(21, min(lit, 12)), ""
    for i, (r, c) in enumerate(_grid(21, 7)):
        x, y = 21 + c * 28, 126 + r * 56
        colour = BRIGHT if i in on else (ink.light if (i + r) % 3 else ink.mid)
        out += _box(x - 0.9, y - 7, 1.8, 8, ink.deep, 0.8)
        out += f'<circle cx="{x}" cy="{y + 6}" r="7" fill="none" stroke="{colour}" stroke-width="3.6"/>'
        out += _box(x - 1.7, y + 13, 3.4, 23, colour, 1) + _box(x, y + 25, 7, 3, colour) + _box(x, y + 31, 6, 3, colour)
    return _svg(out)
