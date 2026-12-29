"""Cover pictures for the reports about signing in, admins and alerts. Drawn like the ones in ``cover_pictures``: A4,
the top 115 mm clear, one bright colour, and a picture that shows a number shows that number.
"""

from __future__ import annotations

from .branding import mix
from .cover_pictures import BRIGHT, GLOW, Ink, _box, _svg

DIM = "#a87f24"  # a line on something bright


def _scene(body: str) -> str:
    """Drawn to fill the page below the headline, then made to end above the dark strip at the foot of the cover."""
    return _svg(f'<g transform="translate(17.85 20.4) scale(0.83)">{body}</g>')


def _ground(y: float, fill: str) -> str:
    return _box(-30, y, 270, 340 - y, fill)


def _spread(total: int, lit: int, most: int) -> tuple[int, set[int]]:
    """How many to draw and which are lit. More than ``most`` are drawn to scale, and one lit is never none."""
    drawn = max(1, min(total, most))
    lit = max(0, min(lit, total))
    if total > most:
        lit = max(1, round(lit * most / total)) if lit else 0
    step = drawn / lit if lit else 0
    return drawn, {int(step * (i + 0.5)) for i in range(lit)}


def rack(ink: Ink, keys: int, lit: int) -> str:
    """A key cabinet with that many keys in it, up to eighteen, and the bright ones the headline is about."""
    drawn, bright = _spread(keys, lit, 18)
    across = 3 if drawn <= 6 else 6
    out = _box(12, 122, 186, 160, ink.deep, 4) + _box(17, 127, 176, 150, ink.base, 2)
    rows = -(-drawn // across)
    k = {1: 2.3, 2: 1.5, 3: 1.0}[rows] if across == 3 else 1.0
    for i in range(drawn):
        r, c = divmod(i, across)
        n = min(across, drawn - r * across)
        x, y = 105 + (c - (n - 1) / 2) * (168 / across), 204 - rows * 23 * k + r * 46 * k
        shade = BRIGHT if i in bright else ink.light
        out += _box(x - 2 * k, y - 1, 4 * k, 6 * k, ink.deep, 1)
        out += (
            f'<g transform="translate({x:.1f} {y + 4 * k:.1f}) scale({k})">'
            f'<circle cx="0" cy="8" r="6.4" fill="none" stroke="{shade}" stroke-width="3.6"/>'
            f'<path d="M-1.8 14h3.6v22h-3.6zM1.8 26h5v3.4h-5zM1.8 31.500h3.6v3.4h-3.6z" fill="{shade}"/></g>'
        )
    return _scene(out)


def crowd(ink: Ink, people: int, lit: int) -> str:
    """People standing together, up to sixty, with some of them in the light."""
    drawn, bright = _spread(people, lit, 60)
    across = max(3, min(12, round((drawn * 2) ** 0.5) + (drawn > 20)))
    across = min(across, drawn)
    rows = -(-drawn // across)
    w = min(182 / across, 160 / rows / 1.42, 96)
    out, i = "", 0
    for r in range(rows):
        n = min(across, drawn - i)
        for c in range(n):
            x = 105 + (c - (n - 1) / 2) * w * 1.04
            y = 290 - (rows - r) * w * 1.42
            shade = BRIGHT if i in bright else (ink.light, ink.mid, mix(ink.light, ink.mid, 0.5))[(r + c * 2) % 3]
            out += f'<circle cx="{x:.1f}" cy="{y + w * 0.26:.1f}" r="{w * 0.21:.1f}" fill="{shade}"/>'
            out += (
                f'<path d="M{x - w * 0.4:.1f} {y + w * 1.22:.1f}v-{w * 0.3:.1f}q0 -{w * 0.38:.1f} {w * 0.4:.1f} '
                f'-{w * 0.38:.1f}t{w * 0.4:.1f} {w * 0.38:.1f}v{w * 0.3:.1f}z" fill="{shade}"/>'
            )
            i += 1
    return _scene(out)


def side_doors(ink: Ink, lit: int) -> str:
    """A building with its front door shut and that many side doors lit, up to four."""
    out = _ground(262, ink.deep) + _box(22, 124, 166, 138, ink.base, 1.5) + _box(17, 119, 176, 7, ink.light)
    for r in range(2):
        for c in range(6):
            out += _box(33 + c * 25.2, 137 + r * 30, 18, 19, ink.mid, 0.8)
    out += _box(88, 204, 34, 58, ink.light) + _box(91, 207, 13.4, 55, ink.deep) + _box(105.6, 207, 13.4, 55, ink.deep)
    for i, x in enumerate((30, 157, 57, 131)):
        on = i < lit
        out += _box(x, 218, 21, 44, GLOW if on else ink.mid, 0.6)
        if on:
            out += f'<path d="M{x} 218l6.500 3.500v44l-6.500 -3.500z" fill="{DIM}"/>'
            out += f'<path d="M{x - 1} 262h23l7 20h-34z" fill="{mix(GLOW, ink.deep, 0.45)}"/>'
        else:
            out += f'<circle cx="{x + 17.5}" cy="241" r="1.1" fill="{ink.deep}"/>'
    return _scene(out)


def windows(ink: Ink, rooms: int, lit: int) -> str:
    """An office block at night with that many rooms, up to twenty-four, and some with the light on."""
    drawn, bright = _spread(rooms, lit, 24)
    across = 1 if drawn == 1 else 2 if drawn <= 4 else 3 if drawn <= 9 else 4
    rows = -(-drawn // across)
    h = min(60.0, 134 / rows)
    top = 270 - rows * h
    out = _ground(280, ink.deep) + _box(33, top - 8, 144, 290 - top, ink.base, 1.5)
    out += _box(28, top - 13, 154, 6, ink.light, 1)
    for i in range(drawn):
        r, c = divmod(i, across)
        n = min(across, drawn - r * across)
        w = 132 / n
        x, y = 39 + c * w, top + r * h
        on = i in bright
        out += _box(x + 4, y + 4, w - 8, h - 8, GLOW if on else ink.mid, 1)
        out += _box(x + w / 2 - 0.6, y + 4, 1.2, h - 8, DIM if on else ink.base)
        out += _box(x + 4, y + h / 2 - 0.6, w - 8, 1.2, DIM if on else ink.base)
    return _scene(out)


def clocks(ink: Ink, lit: int) -> str:
    """Six clocks on a wall, that many of them lit."""
    out = ""
    for i in range(6):
        r, c = divmod(i, 3)
        x, y, on = 41 + c * 64, 163 + r * 76, i < lit
        out += f'<circle cx="{x}" cy="{y}" r="27" fill="{BRIGHT if on else ink.light}"/>'
        out += f'<circle cx="{x}" cy="{y}" r="22.500" fill="{GLOW if on else ink.base}"/>'
        hand = ink.deep if on else ink.light
        turn = (40, 100, 160, 220, 280, 340)[i]
        out += f'<g transform="rotate({turn} {x} {y})">{_box(x - 1.2, y - 17, 2.4, 18, hand, 1)}</g>'
        out += f'<g transform="rotate({turn * 5 % 360} {x} {y})">{_box(x - 1.5, y - 11, 3, 12, hand, 1)}</g>'
    return _scene(out)


def calendar(ink: Ink, days: int, lit: int) -> str:
    """A wall calendar of that many days, up to ninety-one, with some of them marked."""
    drawn, bright = _spread(days, lit, 91)
    out = _box(14, 120, 182, 166, ink.base, 3) + _box(14, 120, 182, 12, ink.light, 3)
    across = 13
    rows = -(-drawn // across)
    w, h = 172 / across, min(21.0, 144 / rows)
    for i in range(drawn):
        r, c = divmod(i, across)
        out += _box(20 + c * w, 137 + r * h, w - 2.2, h - 2.2, BRIGHT if i in bright else ink.mid, 0.8)
    return _scene(out)


def barriers(ink: Ink, total: int, lit: int) -> str:
    """A row of road barriers, up to six. The bright ones are up, so anything drives through."""
    drawn, bright = _spread(total, lit, 6)
    h = min(80, 160 / drawn)
    top = 285 - drawn * h
    out = _ground(top - 5, ink.deep)
    k = min(1.25, h / 27)
    for i in range(drawn):
        y, up = top + (i + 1) * h - 5, i in bright
        out += _box(-30, y - 1, 270, 1.2, ink.base)
        out += _box(24, y - 21 * k, 11 * k, 21 * k, ink.light, 1)
        arm = "".join(
            _box(24 + 11 * k + n * 15, y - 17 * k, 15, 5 * k, (GLOW if n % 2 else BRIGHT) if up else tint)
            for n in range(9)
            for tint in (ink.light if n % 2 else ink.mid,)
        )
        out += (
            f'<g transform="rotate(-{min(24, 60 / drawn):.0f} {24 + 11 * k:.1f} {y - 15 * k:.1f})">{arm}</g>'
            if up
            else arm
        )
    return _scene(out)


def bridges(ink: Ink, others: int) -> str:
    """One building, and up to four neighbours each with a lit bridge to it."""
    out = _ground(278, ink.deep)
    spots = ((8, 206), (162, 176), (8, 152), (162, 226))
    for i, (x, y) in enumerate(spots[: max(0, min(others, 4))]):
        left, w = i % 2 == 0, 40
        if i < 2:
            out += _box(x, (150, 128)[i], w, 278 - (150, 128)[i], ink.mid, 1)
            for r in range(4):
                for c in range(2):
                    out += _box(x + 6 + c * 16, (160, 138)[i] + r * 29, 11, 13, ink.base, 0.6)
        start, end = (x + w, 76) if left else (134, x)
        out += _box(start, y + 12, end - start, 11, GLOW) + _box(start, y + 9, end - start, 3, BRIGHT)
    out += _box(76, 122, 58, 156, ink.light, 1)
    for r in range(6):
        for c in range(3):
            out += _box(83 + c * 16, 131 + r * 23, 11, 13, ink.base, 0.6)
    return _scene(out)


def globe(ink: Ink, places: int) -> str:
    """A globe on its stand, with a pin for each new place, up to twelve."""
    x, y, r = 105, 190, 74
    out = _ground(284, ink.deep)
    out += _box(x - 5, y + r + 2, 10, 16, ink.mid) + _box(x - 34, 276, 68, 8, ink.light, 3)
    out += f'<path d="M{x + 30} {y - 82}a87 87 0 0 1 -30 169" fill="none" stroke="{ink.light}" stroke-width="5"/>'
    out += f'<circle cx="{x}" cy="{y}" r="{r}" fill="{ink.base}"/>'
    lines = "".join(f'<ellipse cx="{x}" cy="{y}" rx="{rx}" ry="{r}"/>' for rx in (24, 52))
    for up in (-48, -25, 0, 25, 48):
        half = (r * r - up * up) ** 0.5
        lines += f'<path d="M{x - half:.1f} {y + up}h{2 * half:.1f}"/>'
    lines += f'<path d="M{x} {y - r}v{2 * r}"/><circle cx="{x}" cy="{y}" r="{r}"/>'
    out += f'<g fill="none" stroke="{ink.light}" stroke-width="1.200" transform="rotate(18 {x} {y})">{lines}</g>'
    spots = (
        (78, 176), (138, 164), (112, 226), (64, 212), (146, 212), (104, 152), (90, 242), (124, 192), (52, 184),
        (158, 186), (84, 202), (128, 246),
    )  # fmt: skip
    for px, py in sorted(spots[: max(0, min(places, 12))], key=lambda p: p[1]):
        out += (
            f'<path d="M{px} {py}c-2.500 -10 -12 -14 -12 -23a12 12 0 0 1 24 0c0 9 -9.500 13 -12 23z" '
            f'fill="{BRIGHT}"/><circle cx="{px}" cy="{py - 23}" r="4.600" fill="{ink.deep}"/>'
        )
    return _scene(out)


def pigeonholes(ink: Ink, total: int, lit: int) -> str:
    """Pigeonholes, up to sixty, with some still open."""
    drawn, bright = _spread(total, lit, 60)
    across = max(2, min(10, round((drawn * 1.2) ** 0.5)))
    rows = -(-drawn // across)
    w, h = 182 / across, 158 / rows
    out = _box(11, 121, 188, 166, ink.deep, 2)
    for i in range(drawn):
        r, c = divmod(i, across)
        x, y, on = 14 + c * w, 125 + r * h, i in bright
        out += _box(x + 1.2, y + 1.2, w - 2.4, h - 2.4, GLOW if on else ink.mid, 0.8)
        if on:
            out += _box(x + 1.2, y + 1.2, w * 0.22, h - 2.4, DIM, 0.4)
        else:
            out += _box(x + w * 0.3, y + h * 0.36, w * 0.4, min(2.0, h * 0.12), ink.deep, 0.5)
    return _scene(out)


def climb(ink: Ink, share: float) -> str:
    """Ten steps up, lit as far as the score has got."""
    out = ""
    for i in range(10):
        h = 16 + i * 14
        on = i < round(max(0.0, min(share, 1.0)) * 10)
        out += _box(10 + i * 19, 284 - h, 18, h, (GLOW if i % 2 else BRIGHT) if on else ink.mid)
        out += _box(10 + i * 19, 284 - h, 18, 2.4, "#ffffff" if on else ink.light)
    return _scene(out + _ground(284, ink.deep))


def lamps(ink: Ink, total: int, lit: int) -> str:
    """A panel of warning lamps, up to twelve, with some still flashing."""
    drawn, bright = _spread(total, lit, 12)
    across = 1 if drawn == 1 else 2 if drawn in (2, 4) else 3 if drawn <= 9 else 4
    rows = -(-drawn // across)
    w, h = 172 / across, 150 / rows
    size = min(w, h) * 0.3
    out = _box(12, 122, 186, 164, ink.deep, 5) + _box(17, 127, 176, 154, ink.base, 3)
    for i in range(drawn):
        r, c = divmod(i, across)
        n = min(across, drawn - r * across)
        x, y, on = 105 + (c - (n - 1) / 2) * w, 129 + (r + 0.5) * h, i in bright
        if on:
            out += f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{size * 1.35:.1f}" fill="{mix(BRIGHT, ink.base, 0.62)}"/>'
        out += f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{size:.1f}" fill="{BRIGHT if on else ink.mid}"/>'
        out += f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{size * 0.62:.1f}" fill="{GLOW if on else ink.base}"/>'
    return _scene(out)


def checklist(ink: Ink, total: int, done: int) -> str:
    """A list on a clipboard, up to ten lines, with the first ones ticked."""
    drawn = max(1, min(total, 10))
    ticked = done if total <= 10 else max(1, round(done * 10 / total)) if done else 0
    out = _box(34, 126, 142, 171, ink.light, 4) + _box(42, 136, 126, 161, "#ffffff", 1)
    out += _box(80, 119, 50, 14, ink.deep, 3)
    h = 146 / drawn if drawn > 5 else 29
    side = min(11.0, h * 0.72)
    for i in range(drawn):
        y = 143 + i * h
        on = i < ticked
        out += _box(50, y, side, side, BRIGHT if on else "#ffffff", 1, "" if on else f' stroke="{ink.light}"')
        if on:
            out += (
                f'<path d="M{50 + side * 0.22:.1f} {y + side * 0.52:.1f}l{side * 0.2:.1f} {side * 0.22:.1f}'
                f'l{side * 0.36:.1f} -{side * 0.46:.1f}" fill="none" stroke="{ink.deep}" stroke-width="1.6"/>'
            )
        out += _box(56 + side, y + side / 2 - 1.5, (84, 66, 76, 58)[i % 4], 3, mix(ink.light, "#ffffff", 0.55), 1)
    return _scene(out)


def switches(ink: Ink, total: int, lit: int) -> str:
    """Light switches on a wall, up to twelve, with that many on."""
    drawn, bright = _spread(total, lit, 12)
    across = min(4, max(1, round(drawn**0.5 + 0.4)))
    rows = -(-drawn // across)
    w, h = 184 / across, min(66.0, 162 / rows)
    out = ""
    for i in range(drawn):
        r, c = divmod(i, across)
        x, y, on = 13 + (c + 0.5) * w, 122 + (r + 0.5) * h, i in bright
        a, b = min(w * 0.38, 20), h * 0.42
        out += _box(x - a, y - b, a * 2, b * 2, BRIGHT if on else ink.light, 2.4)
        out += _box(x - a * 0.42, y - b * 0.62, a * 0.84, b * 1.24, DIM if on else ink.base, 1.5)
        out += _box(x - a * 0.42, y - b * (0.62 if on else 0), a * 0.84, b * 0.62, GLOW if on else ink.mid, 1.5)
    return _scene(out)
