"""Cover pictures for reports about files, sharing, Teams and apps, drawn as ``cover_pictures`` says: A4, with its top
115 mm clear and one bright colour for what the headline counts. The foot of the cover hides what's below 255 mm.

Each takes how many are bright, and lights them all when there are more than it draws.
"""

from __future__ import annotations

from .branding import mix
from .cover_pictures import BRIGHT, GLOW, Ink, _box, _svg

DARK, SHADE = "#a87f24", "#dc9f1f"  # lines on something bright, and its darker side


def _lit(n: int, of: int) -> set[int]:
    """Which ones are bright: spread out, the same every time, and near the middle for a few."""
    middle = (of - 1) / 2
    order = sorted(range(of), key=lambda i: ((i * 0.618 + 0.31) % 1, abs(i - middle)))
    return set(order[: max(0, min(n, of))])


def _dot(x, y, r, fill, more="") -> str:
    return f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}" fill="{fill}"{more}/>'


def _path(d, fill="none", line="", wide=1.6) -> str:
    drawn = f' stroke="{line}" stroke-width="{wide}" stroke-linecap="round" stroke-linejoin="round"' if line else ""
    return f'<path d="{d}" fill="{fill}"{drawn}/>'


def _at(x, y, body, turn=0.0) -> str:
    return f'<g transform="translate({x:.1f} {y:.1f}) rotate({turn:.1f})">{body}</g>'


def drawers(ink: Ink, open_: int, of: int = 12) -> str:
    """A wall of filing drawers, one for each site up to twelve, with that many pulled open."""
    of = max(4, min(of, 12))
    across = 3 if of > 4 else 2
    down = -(-of // across)
    lit, w, h = _lit(open_, of), 178 / across, 128 / down
    out = _box(12, 124, 186, 140, ink.deep, 2)
    for i in range(across * down):
        r, c = divmod(i, across)
        x, y = 16 + c * w, 128 + r * h
        if i >= of:
            out += _box(x + 1.5, y + 1.5, w - 3, h - 3, mix(ink.deep, ink.base, 0.35), 1)
            continue
        on = i in lit
        out += _box(x + 1.5, y + 1.5, w - 3, h - 3, mix(ink.deep, "#000000", 0.35) if on else ink.mid, 1)
        if on:
            for s in range(5):  # what's in it, standing up
                out += _box(x + 6 + s * (w - 16) / 5, y + 3 + s % 2 * 1.6, (w - 16) / 5 - 1, h * 0.5, ink.light, 0.8)
            out += _box(x - 1.5, y + h * 0.42, w + 3, h * 0.62, BRIGHT, 1.2)
        top = y + (h * 0.42 if on else 1.5)
        high = h * 0.62 if on else h - 3
        out += _box(x + w / 2 - 9, top + high * 0.24, 18, high * 0.24, GLOW if on else ink.light, 0.6)
        out += _box(x + w / 2 - 7, top + high * 0.66, 14, 2.2, DARK if on else ink.deep, 1.1)
    return _svg(out)


def boxes(ink: Ink, left: int) -> str:
    """Packed boxes stacked by a wall, that many of them left behind by somebody."""
    lit, out, i = _lit(left, 12), "", 0
    for r, n in enumerate((3, 4, 5)):
        for c in range(n):
            x, y, on = 105 - n * 19.5 + c * 39 + 1, 134 + r * 40, i in lit
            face, side, line = (BRIGHT, GLOW, DARK) if on else (ink.mid, ink.light, ink.base)
            out += _box(x, y + 7, 37, 32, face, 0.8) + _path(f"M{x} {y + 7}l3 -6h31l3 6z", side)
            out += _box(x + 15.5, y + 1, 6, 15, SHADE if on else ink.base)
            out += _box(x + 5, y + 24, 14, 2, line, 1) + _box(x + 5, y + 28, 9, 2, line, 1)
            i += 1
    return _svg(out + _box(0, 253.5, 210, 44, ink.deep))


def sheets(ink: Ink, out_: int) -> str:
    """Papers blowing about, that many of them out in the light."""
    spots = (
        (28, 142, -14), (70, 134, 9), (112, 146, -7), (154, 132, 16), (190, 158, -10), (48, 182, 12), (92, 188, -16),
        (136, 184, 8), (176, 200, 18), (22, 222, -8), (68, 230, 15), (112, 230, -5), (154, 236, -14), (196, 240, 9),
    )  # fmt: skip
    lit, out = _lit(out_, len(spots)), ""
    for i, (x, y, turn) in enumerate(spots):
        on = i in lit
        paper, line = (GLOW, DARK) if on else (ink.mid if i % 2 else ink.light, ink.base)
        body = _path("M-14 -19h20l8 8v30h-28z", paper) + _path("M6 -19v8h8z", BRIGHT if on else ink.deep)
        for n, wide in enumerate((18, 20, 13, 20, 9)):
            body += _box(-10, -8 + n * 5, wide, 1.6, line, 0.8)
        out += _at(x, y, body, turn)
    return _svg(out)


def hooks(ink: Ink, bare: int, of: int = 18) -> str:
    """A key cabinet with a hook for each site, up to 18, that many of them with no key."""
    of = max(2, min(of, 18))
    down = 1 if of <= 4 else 2 if of <= 10 else 3
    across, big = -(-of // down), (2.1, 1.45, 1.0)[down - 1]
    lit, out = _lit(bare, of), _box(10, 124, 190, 150, ink.deep, 3)
    for i in range(of):
        r, c = divmod(i, across)
        x, y = 105 + (c - (across - 1) / 2) * 178 / across, 136 + big * 6 + r * 126 / down
        one = _path("M0 -6v7", line=ink.mid, wide=3)
        if i in lit:
            one = _dot(0, 13, 12, "none", f' stroke="{BRIGHT}" stroke-width="1.6" stroke-dasharray="3 2.6"')
            one += _path("M0 -6v11q0 5 5 5", line=GLOW, wide=3)
        else:
            shade = ink.light if i % 2 else mix(ink.light, "#ffffff", 0.12)
            one += _dot(0, 7, 6, "none", f' stroke="{shade}" stroke-width="3.4"')
            one += _path("M-1.6 13h3.2v17h-3.2zM1.6 20h4v3h-4zM1.6 25h3v3h-3z", shade)
        out += f'<g transform="translate({x:.1f} {y:.1f}) scale({big})">{one}</g>'
    return _svg(out)


def badges(ink: Ink, visitors: int) -> str:
    """Passes hanging in two rows, that many of them a visitor's."""
    lit, out = _lit(visitors, 10), ""
    for i in range(10):
        r, c = divmod(i, 5)
        x, y, on = 25 + c * 40, 158 + r * 64, i in lit
        card, line, strap = (GLOW, DARK, BRIGHT) if on else (ink.light, ink.base, ink.mid)
        out += _path(f"M{x - 9} {y - 42 + r * 8}L{x} {y - 8}L{x + 9} {y - 42 + r * 8}", line=strap, wide=3)
        out += _box(x - 14, y - 8, 28, 38, card, 2.5) + _box(x - 4, y - 5.5, 8, 2.2, line, 1.1)
        out += _dot(x, y + 6, 4.2, line) + _path(f"M{x - 7.5} {y + 18}q0 -7 7.5 -7t7.5 7z", line)
        out += _box(x - 9, y + 21.5, 18, 2, line, 1) + _box(x - 6, y + 25, 12, 1.6, line, 0.8)
    return _svg(out)


def visitors(ink: Ink, outside: int) -> str:
    """People standing together, that many of them from somewhere else."""
    lit, out, i = _lit(outside, 13), "", 0
    for r, (n, size) in enumerate(((5, 0.86), (4, 1.0), (4, 1.16))):
        for c in range(n):
            x = 105 + (c - (n - 1) / 2) * 44 * (0.94 + r * 0.06) + (9 if r == 2 else 0)
            y, on = 148 + r * 32, i in lit
            shade = mix(ink.light, ink.base, 0.55 - r * 0.25)
            fill = BRIGHT if on else shade
            out += _dot(x, y, 9 * size, GLOW if on else mix(shade, "#ffffff", 0.14))
            out += _path(
                f"M{x - 17 * size:.1f} 275V{y + 26 * size:.1f}q0 -{14 * size:.1f} {17 * size:.1f} -{14 * size:.1f}"
                f"t{17 * size:.1f} {14 * size:.1f}V275z",
                fill,
                mix(ink.base, "#000000", 0.12),
                1.2,
            )
            i += 1
    return _svg(out)


def rooms(ink: Ink, quiet: int, of: int = 9) -> str:
    """Meeting tables from above, one for each team up to nine, and that many with nobody sitting there."""
    of = max(3, min(of, 9))
    lit, out, down = _lit(quiet, of), "", -(-of // 3)
    for i in range(of):
        r, c = divmod(i, 3)
        x, y, on = 38 + c * 67, 190 + (r - (down - 1) / 2) * 46, i in lit
        for sx, sy in ((-13, -14.5), (0, -14.5), (13, -14.5), (-13, 14.5), (0, 14.5), (13, 14.5), (-25, 0), (25, 0)):
            if on:
                out += _box(x + sx - 3.6, y + sy - 3.6, 7.2, 7.2, "none", 2, f' stroke="{BRIGHT}" stroke-width="1.3"')
            else:
                out += _dot(x + sx, y + sy, 4.6, mix(ink.deep, "#000000", 0.2)) + _dot(x + sx, y + sy, 2.6, ink.light)
        out += _box(x - 20, y - 9.5, 40, 19, BRIGHT if on else ink.light, 6)
        out += _box(x - 17, y - 6.5, 34, 13, GLOW if on else ink.mid, 4)
    return _svg(out)


def steps(ink: Ink, worth_a_look: int) -> str:
    """Footprints going across, that many of them in the light."""
    inside = [i for i in range(14) if i % 7 not in (0, 6)] + [6, 7, 0, 13]  # whole ones first
    lit, out = {inside[i] for i in _lit(min(worth_a_look, 10), 10)}, ""
    lit |= set(inside[10 : max(worth_a_look, 10)])
    for i in range(14):
        track, n = divmod(i, 7)
        x = 14 + n * 30 + track * 4
        y = (168 if track == 0 else 222) - n * 5 + (8 if n % 2 else -8)
        fill = BRIGHT if i in lit else (ink.light if n % 2 else ink.mid)
        foot = _path("M-13 0q0 -7.5 9 -7.5q6 0 11 1.5q7 1.5 7 6t-7 6q-5 1.5 -11 1.5q-9 0 -9 -7.5z", fill)
        foot += _path("M-29 0q0 -5.5 6 -5.5h6v11h-6q-6 0 -6 -5.5z", fill)
        out += _at(x + 8, y, foot, -10)
    return _svg(out)


def switches(ink: Ink, moved: int) -> str:
    """A panel of switches, that many of them moved."""
    lit, out = _lit(moved, 18), _box(10, 122, 190, 160, ink.deep, 3)
    for i in range(18):
        r, c = divmod(i, 6)
        x, y, on = 19 + c * 29.6, 131 + r * 42, i in lit
        out += _box(x, y, 24, 35, ink.base, 2.5) + _box(x + 7, y + 6, 10, 23, mix(ink.deep, "#000000", 0.3), 5)
        out += _box(x + 5.5, y + (5 if on else 17), 13, 13, BRIGHT if on else ink.light, 3)
        out += _box(x + 8, y + (10.6 if on else 22.6), 8, 1.8, DARK if on else ink.base, 0.9)
    return _svg(out)


def umbrellas(ink: Ink, up: int, of: int = 4) -> str:
    """People out in the rain, one for each place, and that many under an umbrella."""
    out = ""
    for i in range(66):
        x, y = (i * 131.3) % 214 - 2, 120 + (i * 53.7) % 134
        out += _path(f"M{x} {y}l-2 8", line=ink.mid, wide=1.1)
    for i in range(of):
        x, on = 105 + (i - (of - 1) / 2) * 176 / of, i < up
        if on:
            shade = _path(f"M{x - 20} 172L{x - 28} 262h56L{x + 20} 172z", ink.base)  # it's dry here
            canopy = f"M{x - 23} 172a23 23 0 0 1 46 0q-3.8 -4 -7.7 0q-3.8 -4 -7.6 0q-3.8 -4 -7.7 0q-3.8 -4 -7.7 0"
            canopy += "q-3.8 -4 -7.6 0q-3.8 -4 -7.7 0z"
            out += (
                shade + _path(canopy, BRIGHT) + _path(f"M{x} 171v38", line=GLOW, wide=2) + _box(x - 1, 145, 2, 6, GLOW)
            )
        body = ink.light if on else mix(ink.light, ink.base, 0.45)
        out += _dot(x - 5, 193, 7.6, body) + _path(f"M{x - 18} 262v-44q0 -14 13 -14t13 14v44z", body)
    return _svg(out)


def hourglasses(ink: Ink, soon: int, of: int = 10) -> str:
    """An hourglass for each thing that can still be brought back, up to ten, that many of them nearly run out."""
    of = max(1, min(of, 10))
    across = min(of, 5)
    lit, out = _lit(soon, of), ""
    big = 2.3 if of == 1 else 1.7 if of <= 3 else 1.0
    for i in range(of):
        r, c = divmod(i, 5)
        n = min(across, of - r * 5)
        x = 105 + (c - (n - 1) / 2) * (62 if of <= 3 else 39)
        y = (190 if of <= 5 else 158) + r * 64
        on = i in lit
        frame, glass = (BRIGHT, mix(GLOW, ink.base, 0.72)) if on else (ink.light, ink.mid)
        sand = GLOW if on else mix(ink.light, "#ffffff", 0.35)
        body = _path("M-11 -23h22q0 13 -9 23q9 10 9 23h-22q0 -13 9 -23q-9 -10 -9 -23z", glass)
        if on:  # a little left above, and the rest below
            body += _path("M-3.8 -6h7.6l-3.8 5.5z", sand) + _path(
                "M-10.6 21q2 -13 10.6 -14.500q8.6 1.5 10.6 14.500z", sand
            )
        else:
            body += _path("M-9.8 -16h19.600q-2.2 9 -9.8 15.500q-7.6 -6.5 -9.8 -15.500z", sand)
            body += _path("M-9 21q4 -6 9 -6.500q5 .5 9 6.500z", sand)
        body += _box(-14, -27, 28, 4.6, frame, 1.6) + _box(-14, 22, 28, 4.6, frame, 1.6)
        out += f'<g transform="translate({x:.1f} {y}) scale({big})">{body}</g>'
    return _svg(out)


def plugs(ink: Ink, look: int, of: int = 15) -> str:
    """A wall of sockets, up to 15 with something plugged in, and that many in the light."""
    of = max(0, min(max(of, look), 15))
    used = sorted(_lit(of, 15))
    on, out = {used[i] for i in _lit(look, of)} if of else set(), ""
    for i in range(15):
        r, c = divmod(i, 5)
        x, y = 25 + c * 40, 142 + r * 43
        out += _box(x - 16, y - 16, 32, 32, ink.mid, 4) + _box(x - 13, y - 13, 26, 26, ink.base, 3)
        if i not in used:
            out += _box(x - 1.6, y - 8, 3.2, 6, ink.deep, 0.6)
            out += _box(x - 8, y + 2, 5, 3, ink.deep, 0.6) + _box(x + 3, y + 2, 5, 3, ink.deep, 0.6)
            continue
        body, line = (BRIGHT, SHADE) if i in on else (ink.light, ink.mid)
        out += _path(f"M{x} {y + 7}q0 14 9 15t9 14", line=body, wide=2.6)
        out += _box(x - 10, y - 10, 20, 19, body, 4.5) + _box(x - 5.5, y - 5, 11, 8, line, 2)
    return _svg(out)


def bulbs(ink: Ink, on: int) -> str:
    """Bulbs on long wires, that many of them left on."""
    lit, out = _lit(on, 12), ""
    for i in range(12):
        x, y = 12 + i * 17, (168, 214, 186, 236, 160, 204, 226, 176, 218, 164, 232, 192)[i]
        burning = i in lit
        out += _path(f"M{x} 118V{y - 12}", line=ink.deep, wide=1.2)
        if burning:
            out += _dot(x, y + 3, 15, mix(GLOW, ink.base, 0.78)) + _dot(x, y + 3, 11.5, mix(GLOW, ink.base, 0.6))
        out += _dot(x, y + 3, 7.6, BRIGHT if burning else ink.mid)
        out += _path(f"M{x - 5} {y - 2}L{x - 3} {y - 8}h6L{x + 5} {y - 2}z", BRIGHT if burning else ink.mid)
        out += _box(x - 3.2, y - 13, 6.4, 6, ink.light, 1)
        out += _path(
            f"M{x - 2.6} {y + 5}l1.3 -4l1.3 3l1.3 -3l1.3 4", line="#ffffff" if burning else ink.light, wide=0.9
        )
    return _svg(out)


def bubbles(ink: Ink, unknown: int) -> str:
    """People's questions going off in all directions, that many of them somewhere nobody has agreed to."""
    spots = (
        (30, 140, 40, 24), (88, 134, 48, 26), (152, 144, 52, 28), (24, 184, 34, 22), (74, 182, 46, 28),
        (134, 190, 42, 24), (186, 192, 36, 24), (42, 226, 50, 28), (104, 232, 44, 24), (164, 236, 54, 28),
    )  # fmt: skip
    lit, out = _lit(unknown, len(spots)), ""
    for i, (x, y, w, h) in enumerate(spots):
        fill, line = (BRIGHT, DARK) if i in lit else (ink.light if i % 3 else ink.mid, ink.base)
        side = 1 if i % 2 else -1
        out += _box(x - w / 2, y - h / 2, w, h, fill, 7)
        out += _path(f"M{x + side * w * 0.14:.1f} {y + h / 2 - 1}l{side * 11} 9v-10z", fill)
        for n, wide in enumerate((0.66, 0.44)):
            out += _box(x - w * 0.34, y - 4.5 + n * 6, w * wide, 2.4, line, 1.2)
    return _svg(out)


def robots(ink: Ink, look: int, of: int = 9) -> str:
    """A robot for each agent, up to nine, and that many looking your way with their lights on."""
    of = max(1, min(of, 9))
    lit, out = _lit(look, of), ""
    across = of if of <= 3 else 3
    down = -(-of // across)
    big = {1: 2.1 if of == 1 else 1.45, 2: 1.2, 3: 0.72}[down]
    for i in range(of):
        r, c = divmod(i, across)
        n = min(across, of - r * across)
        x, y = 105 + (c - (n - 1) / 2) * 63, 192 + (r - (down - 1) / 2) * (124 / down)
        body, eye = (BRIGHT, "#ffffff") if i in lit else (ink.light, ink.base)
        face = mix(ink.deep, "#000000", 0.25) if i in lit else ink.deep
        one = _path("M0 -17v-6", line=body, wide=2) + _dot(0, -25, 3, GLOW if i in lit else ink.mid)
        one += _box(-20.5, -8, 41, 13, SHADE if i in lit else ink.mid, 3) + _box(-17, -17, 34, 29, body, 6)
        one += _box(-13, -11, 26, 13, face, 5) + _dot(-6, -4.5, 2.7, eye) + _dot(6, -4.5, 2.7, eye)
        one += _box(-6, 6, 12, 2, face, 1) + _path("M-14 27v-6q0 -6 6 -6h16q6 0 6 6v6z", body)
        out += f'<g transform="translate({x:.1f} {y:.1f}) scale({big})">{one}</g>'
    return _svg(out)
