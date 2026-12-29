"""Cover pictures for the reports about people, groups, licences, use and phones. Each counts what its cover's sentence
counts, in the bright colour, up to as many as fit (``cover_pictures`` says how they're drawn)."""

from __future__ import annotations

from collections.abc import Callable
from math import ceil, cos, pi, sin

from .branding import mix
from .cover_pictures import BRIGHT, GLOW, Ink, _box, _svg

TOP, FOOT, LEFT, WIDE = 122.0, 257.0, 14.0, 182.0  # the part of the cover that's under the words and over the foot
SHADE = "#a87f24"  # a shadow on the bright colour


def _spread(n: int, lit: int) -> set[int]:
    """Which of ``n`` places are lit: spread over them, so they don't read as a row that was picked first."""
    lit = max(0, min(lit, n))
    order = sorted(range(n), key=lambda i: (i * 0.618034 + 0.35) % 1)
    return set(order[:lit])


def _places(n: int, shape: float = 1.0) -> list[tuple[float, float, float]]:
    """(centre x, centre y, room) for ``n`` things that are ``shape`` times as tall as they're wide."""
    n, high, best = max(n, 1), FOOT - TOP, (0.0, 1)
    for across in range(1, n + 1):
        room = min(WIDE / across, high / ceil(n / across) / shape)
        best = max(best, (room, across))
    room, across = min(best[0], 62.0), best[1]
    down = ceil(n / across)
    step_x, step_y = min(WIDE / across, room * 1.25), min(high / down, room * shape * 1.25)
    top = TOP + (high - step_y * down) / 2 + step_y / 2
    out = []
    for i in range(n):
        r, c = divmod(i, across)
        mine = across if r < down - 1 else n - across * (down - 1)
        out.append((105 + (c - (mine - 1) / 2) * step_x, top + r * step_y, room))
    return out


def _many(draw: Callable[[float, float, float, bool], str], n: int, lit: int, most: int, shape: float = 1.0) -> str:
    n = min(max(n, lit, 1), most)
    on = _spread(n, lit)
    return "".join(draw(x, y, size, i in on) for i, (x, y, size) in enumerate(_places(n, shape)))


def people(ink: Ink, everyone: int, lit: int) -> str:
    """Everybody, as a wall of portraits, with that many of them picked out."""

    def one(x, y, s, on):
        w = s * 0.86
        card, body = (BRIGHT, ink.deep) if on else (ink.mid, ink.light)
        return (
            _box(x - w / 2, y - w / 2, w, w, card, w * 0.12)
            + f'<circle cx="{x:.1f}" cy="{y - w * 0.12:.1f}" r="{w * 0.17:.1f}" fill="{body}"/>'
            + f'<path d="M{x - w * 0.32:.1f} {y + w * 0.5:.1f}v-{w * 0.08:.1f}q0 -{w * 0.28:.1f} {w * 0.32:.1f} '
            f'-{w * 0.28:.1f}t{w * 0.32:.1f} {w * 0.28:.1f}v{w * 0.08:.1f}z" fill="{body}"/>'
        )

    return _svg(_many(one, everyone, lit, 96))


def windows(ink: Ink, lit: int) -> str:
    """An office at night, with that many lights left on (up to forty)."""
    wide, down = 8, 5
    on = _spread(wide * down, min(lit, 40))
    out = _box(22, 126, 166, 140, ink.deep) + _box(17, 121, 176, 7, mix(ink.deep, "#000000", 0.25))
    for i in range(wide * down):
        r, c = divmod(i, wide)
        x, y = 31 + c * 18.9, 136 + r * 24
        pane = GLOW if i in on else ink.base
        out += _box(x, y, 14, 17, pane, 0.6)
        out += _box(x + 6.5, y, 1, 17, SHADE if i in on else ink.deep)
        if i in on:
            out += _box(x, y + 17, 14, 1.4, BRIGHT)
    return _svg(out)


def badges(ink: Ink, everyone: int, lit: int) -> str:
    """A name badge for each new starter, and which of them isn't ready."""

    def one(x, y, s, on):
        w, h = s * 0.7, s * 0.98
        card, words = (BRIGHT, ink.deep) if on else (ink.light, ink.base)
        top = y - h * 0.36
        return (
            f'<path d="M{x - w * 0.3:.1f} {top - h * 0.24:.1f}L{x:.1f} {top + h * 0.05:.1f}L{x + w * 0.3:.1f} '
            f'{top - h * 0.24:.1f}" fill="none" stroke="{ink.deep}" stroke-width="{s * 0.05:.1f}"/>'
            + _box(x - w / 2, top, w, h * 0.86, card, w * 0.08)
            + _box(x - w * 0.12, top + h * 0.05, w * 0.24, h * 0.045, words, h * 0.02)
            + f'<circle cx="{x:.1f}" cy="{top + h * 0.3:.1f}" r="{w * 0.17:.1f}" fill="{words}"/>'
            + _box(x - w * 0.32, top + h * 0.55, w * 0.64, h * 0.06, words, h * 0.02)
            + _box(x - w * 0.22, top + h * 0.66, w * 0.44, h * 0.045, words, h * 0.02)
        )

    return _svg(_many(one, everyone, lit, 40, 1.25))


def coats(ink: Ink, left: int) -> str:
    """A coat still on its peg for each person who has gone (up to twelve), and the pegs that are free."""
    pegs = max(4, min(left, 12))
    across = pegs if pegs <= 6 else ceil(pegs / 2)
    down = ceil(pegs / across)
    on = set((1, 2, 0, 3)[:left]) if pegs == 4 else _spread(pegs, left)
    step, high = WIDE / across, (FOOT - TOP) / down
    size, out = min(step / 40, high / 100), ""
    for r in range(down):
        out += _box(0, TOP + 4 + r * high, 210, 6, ink.deep)
    for i in range(pegs):
        r, c = divmod(i, across)
        x, y = LEFT + step * (c + 0.5), TOP + 7 + r * high
        out += f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{3.4 * size:.1f}" fill="{ink.light}"/>'
        if i not in on:
            continue
        p = lambda dx, dy: f"{x + dx * size:.1f} {y + dy * size:.1f}"  # noqa: E731, B023
        out += (
            f'<path d="M{p(-5, 3)}L{p(5, 3)}L{p(15, 12)}L{p(18, 55)}L{p(11, 56)}L{p(10, 28)}L{p(12, 84)}L{p(-12, 84)}'
            f'L{p(-10, 28)}L{p(-11, 56)}L{p(-18, 55)}L{p(-15, 12)}z" fill="{BRIGHT}"/>'
            f'<path d="M{p(-5, 3)}L{p(0, 22)}L{p(5, 3)}z" fill="{SHADE}"/>'
            f'<path d="M{p(0, 22)}L{p(0, 84)}" stroke="{SHADE}" stroke-width="{1.2 * size:.1f}"/>'
        )
        for dy in (32, 45, 58):
            out += f'<circle cx="{x + 3.5 * size:.1f}" cy="{y + dy * size:.1f}" r="{1.3 * size:.1f}" fill="{SHADE}"/>'
    return _svg(out)


def table(ink: Ink, guests: int, quiet: int) -> str:
    """A place laid at a table for each guest (up to thirty), and those nobody sits at."""

    def one(x, y, s, on):
        plate, rim = (BRIGHT, GLOW) if on else (ink.light, ink.mid)
        r = s * 0.27
        return (
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}" fill="{plate}"/>'
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r * 0.68:.1f}" fill="{rim}"/>'
            + _box(x - s * 0.4, y - r * 0.8, s * 0.035, r * 1.6, plate, s * 0.01)
            + _box(x + s * 0.37, y - r * 0.8, s * 0.035, r * 1.6, plate, s * 0.01)
        )

    return _svg(_box(8, TOP - 4, 194, FOOT - TOP + 60, ink.deep, 5) + _many(one, guests, quiet, 30))


def offices(ink: Ink, others: int, lit: int) -> str:
    """The other organisations with a way in, as buildings (up to thirty), and those to look at first."""
    n = min(max(others, lit, 1), 30)
    on, rows = _spread(n, lit), 1 if n <= 7 else 2 if n <= 16 else 3
    out, i = "", 0
    across = ceil(n / rows)
    for r in range(rows):
        mine = min(across, n - i)
        step = WIDE / max(mine, 3)
        ground = FOOT + 4 - (rows - 1 - r) * 44
        out += _box(0, ground - 0.5, 210, 60, mix(ink.base, ink.deep, 0.35 + 0.25 * r))
        for c in range(mine):
            w = min(step * 0.78, 34)
            h = min((58 if rows > 1 else 112) * (0.62 + 0.38 * ((i * 7 + 3) % 5) / 4), ground - TOP)
            x, y = 105 + (c - (mine - 1) / 2) * step - w / 2, ground - h
            wall, pane = (BRIGHT, SHADE) if i in on else (ink.light if i % 2 else ink.mid, ink.base)
            out += _box(x, y, w, h, wall, 0.8)
            for wy in range(int((h - 8) // 9)):
                for wx in range(3):
                    out += _box(x + w * (0.14 + wx * 0.28), y + 5 + wy * 9, w * 0.16, 4.6, pane)
            i += 1
    return _svg(out)


def meetings(ink: Ink, groups: int, lit: int) -> str:
    """A table with people round it for each group (up to thirty). The bright ones have an empty chair at the head."""

    def one(x, y, s, on):
        r, seats = s * 0.2, 7
        out = f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}" fill="{ink.deep}"/>'
        for k in range(seats):
            a = -pi / 2 + k * 2 * pi / seats
            px, py = x + cos(a) * s * 0.34, y + sin(a) * s * 0.34
            if k == 0 and on:
                out += (
                    f'<circle cx="{px:.1f}" cy="{py:.1f}" r="{s * 0.085:.1f}" fill="none" stroke="{BRIGHT}" '
                    f'stroke-width="{s * 0.035:.1f}"/>'
                )
            else:
                out += f'<circle cx="{px:.1f}" cy="{py:.1f}" r="{s * 0.075:.1f}" fill="{ink.light}"/>'
        ring = f' stroke="{BRIGHT}" stroke-width="{s * 0.03:.1f}"' if on else ""
        return out + f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r * 0.72:.1f}" fill="{ink.mid}"{ring}/>'

    return _svg(_many(one, groups, lit, 30))


def circles(ink: Ink, groups: int, lit: int) -> str:
    """Groups as circles that overlap (up to forty), with that many picked out."""

    def one(x, y, s, on):
        colour, wide = (BRIGHT, 0.075) if on else (ink.light, 0.045)
        return (
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{s * 0.6:.1f}" fill="none" stroke="{colour}" '
            f'stroke-width="{s * wide:.1f}"/><circle cx="{x:.1f}" cy="{y:.1f}" r="{s * 0.07:.1f}" fill="{colour}"/>'
        )

    n = min(max(groups, lit, 1), 40)
    on = _spread(n, lit)
    placed = [(i in on, one(x, y, s, i in on)) for i, (x, y, s) in enumerate(_places(n))]
    return _svg("".join(drawn for _, drawn in sorted(placed, key=lambda p: p[0])))


def cartons(ink: Ink, everything: int, lit: int) -> str:
    """Boxes stacked in a store room (up to forty), with those to sort out picked out."""

    def one(x, y, s, on):
        w, h = s * 0.92, s * 0.74
        front, tape = (BRIGHT, SHADE) if on else (ink.light, ink.mid)
        return (
            _box(x - w / 2, y - h / 2, w, h, front, s * 0.02)
            + _box(x - w / 2, y - h / 2, w, h * 0.2, tape, s * 0.02)
            + _box(x - w * 0.07, y - h / 2, w * 0.14, h * 0.36, tape)
            + _box(x + w * 0.16, y + h * 0.2, w * 0.24, h * 0.14, tape)
        )

    return _svg(_many(one, everything, lit, 40, 0.8))


def coins(ink: Ink, amounts: list[float], lit: int = 0) -> str:
    """A pile of coins for each amount (up to seven), to scale, with one pile in the light."""
    amounts = [max(a, 0) for a in amounts[:7]] or [0]
    top, step = max(amounts) or 1, WIDE / max(len(amounts), 3)
    w, thick = min(step * 0.8, 44), 6.2
    most = int((FOOT - TOP - 6) // thick)
    out = _box(0, FOOT, 210, 60, ink.deep)
    for i, amount in enumerate(amounts):
        x = 105 + (i - (len(amounts) - 1) / 2) * step
        face, edge = (BRIGHT, SHADE) if i == lit else (ink.light, ink.mid)
        for k in range(max(round(amount / top * most), 1 if amount else 0)):
            nudge = ((k * 5 + i * 3) % 4 - 1.5) * 0.5
            out += _box(x - w / 2 + nudge, FOOT - (k + 1) * thick, w, thick - 0.9, face, 2.2)
            out += _box(x - w / 2 + nudge + 3, FOOT - (k + 1) * thick + thick - 2.5, w - 6, 0.9, edge, 0.4)
    return _svg(out)


def parcels(ink: Ink, large: int) -> str:
    """A large box with something small in it, for each licence that's more than somebody needs (up to twenty)."""

    def one(x, y, s, on):
        w, h, line = s * 0.8, s * 0.74, s * 0.035
        left, foot = x - w / 2, y + h / 2
        return (
            _box(left, y - h * 0.3, w, h * 0.8, ink.deep, s * 0.01)
            + f'<path d="M{left:.1f} {y - h * 0.3:.1f}l-{s * 0.08:.1f} -{h * 0.2:.1f}M{left + w:.1f} {y - h * 0.3:.1f}'
            f'l{s * 0.08:.1f} -{h * 0.2:.1f}" stroke="{ink.light}" stroke-width="{line * 1.4:.1f}"/>'
            f'<path d="M{left:.1f} {y - h * 0.3:.1f}V{foot:.1f}H{left + w:.1f}V{y - h * 0.3:.1f}" fill="none" '
            f'stroke="{ink.light}" stroke-width="{line * 1.4:.1f}"/>'
            + _box(x - s * 0.11, foot - s * 0.25, s * 0.22, s * 0.22, BRIGHT, s * 0.015)
            + _box(x - s * 0.018, foot - s * 0.25, s * 0.036, s * 0.22, SHADE)
        )

    return _svg(_many(one, large, large, 20))


TOOLS = (  # in a square from -10 to 10
    "M-8 -9h16v6h-6v12h-4v-12h-6z",  # a hammer
    "M-2 -9h4v9h2v9h-8v-9h2z",  # a screwdriver
    "M-7 -9l4 0v5h6v-5h4v8l-4 3v7h-6v-7l-4 -3z",  # a spanner
    "M-9 2l14 -9l4 0l0 5l-16 7zM5 -7l4 0l0 9l-4 0z",  # a saw
    "M-9 -3h13v-4l5 7l-5 7v-4h-13z",  # an arrow bit
    "M-6 -9h12v5h-12zM-3 -4h6v13h-6z",  # a chisel
    "M-8 -6h16v4h-16zM-3 -2h6v10h-6z",  # a mallet
    "M0 -9l6 8h-3v10h-6v-10h-3z",  # a punch
)


def pegboard(ink: Ink, everything: int, missing: int) -> str:
    """A tool on a board for each feature (up to twelve), and an outline where one is missing."""
    n = min(max(everything, missing, 1), 12)
    out = _box(8, TOP - 5, 194, FOOT - TOP + 12, ink.deep, 3)
    for r in range(9):
        for c in range(13):
            out += f'<circle cx="{15 + c * 15}" cy="{TOP + 4 + r * 15.5:.1f}" r="0.9" fill="{ink.base}"/>'
    for i, (x, y, s) in enumerate(_places(n)):
        k = s / 26
        gone = i >= n - missing
        look = f'fill="none" stroke="{BRIGHT}" stroke-width="1.1" stroke-dasharray="2.200 1.4"' if gone else ""
        shape = TOOLS[i % len(TOOLS)]
        out += (
            f'<path transform="translate({x:.1f} {y:.1f}) scale({k:.2f})" d="{shape}" '
            f"{look or f'fill={chr(34)}{ink.light}{chr(34)}'}/>"
        )
    return _svg(out)


def tickets(ink: Ink, everything: int, lit: int) -> str:
    """A ticket for each licence (up to 120), with the new ones picked out."""

    def one(x, y, s, on):
        w, h = s * 0.88, s * 0.46
        face, line = (BRIGHT, SHADE) if on else (ink.light, ink.base)
        return (
            _box(x - w / 2, y - h / 2, w, h, face, s * 0.05)
            + _box(x + w * 0.2, y - h * 0.4, s * 0.025, h * 0.8, line)
            + _box(x - w * 0.38, y - h * 0.16, w * 0.4, h * 0.1, line)
            + _box(x - w * 0.38, y + h * 0.08, w * 0.26, h * 0.1, line)
        )

    return _svg(_many(one, everything, lit, 120, 0.58))


def mugs(ink: Ink, everyone: int, lit: int) -> str:
    """A mug on the shelf for everybody (up to 96), and those nobody has picked up."""
    n = min(max(everyone, lit, 1), 96)
    on, places, out = _spread(n, lit), _places(n, 1.1), ""
    for y in sorted({round(p[1], 1) for p in places}):
        out += _box(0, y + places[0][2] * 0.36, 210, places[0][2] * 0.07, ink.deep)
    for i, (x, y, s) in enumerate(places):
        face, shade = (BRIGHT, SHADE) if i in on else (ink.light, ink.mid)
        w, h = s * 0.46, s * 0.56
        out += (
            f'<circle cx="{x + w * 0.52:.1f}" cy="{y + h * 0.1:.1f}" r="{s * 0.13:.1f}" fill="none" stroke="{face}" '
            f'stroke-width="{s * 0.06:.1f}"/>'
            + _box(x - w * 0.6, y - h * 0.36, w, h, face, s * 0.05)
            + _box(x - w * 0.6, y - h * 0.36, w, h * 0.12, shade, s * 0.04)
        )
    return _svg(out)


def planes(ink: Ink, everyone: int, grounded: int) -> str:
    """A paper plane for each person with Copilot (up to sixty), and those that haven't left the ground."""

    def one(x, y, s, on):
        k, turn = s / 24, 0 if on else -18
        face, fold = (BRIGHT, SHADE) if on else (ink.light, ink.mid)
        return (
            f'<g transform="translate({x:.1f} {y:.1f}) rotate({turn}) scale({k:.2f})">'
            f'<path d="M-10 -3L11 -7L-3 4z" fill="{face}"/><path d="M-3 4L11 -7L2 8z" fill="{fold}"/>'
            f'<path d="M-3 4L-3 9L0 5.500z" fill="{ink.deep}"/></g>'
        )

    return _svg(_many(one, everyone, grounded, 60, 0.8))


def drawers(ink: Ink, lit: int) -> str:
    """Filing cabinets, with that many drawers left open (up to twelve)."""
    on, out = _spread(12, lit), _box(0, FOOT, 210, 60, ink.deep)
    for i in range(12):
        c, r = divmod(i, 4)
        x, y = 16 + c * 61, TOP + 2 + r * 33
        if not r:
            out += _box(x - 2, y - 3, 60, FOOT - y + 3, ink.deep, 1.5)
        if i in on:
            out += _box(x + 6, y - 1, 7, 9, "#ffffff", 0.6) + _box(x + 16, y - 3, 7, 11, "#ffffff", 0.6)
            out += _box(x + 27, y - 1, 7, 9, "#ffffff", 0.6) + _box(x + 38, y - 2, 7, 10, "#ffffff", 0.6)
            out += _box(x - 3, y + 6, 62, 25, BRIGHT, 1) + _box(x + 20, y + 16, 16, 3.4, SHADE, 1.5)
        else:
            out += _box(x, y, 56, 30, ink.light, 1) + _box(x + 20, y + 13, 16, 3, ink.base, 1.5)
    return _svg(out)


def phones(ink: Ink, everything: int, silent: int) -> str:
    """A desk phone for each number (up to sixty), and those nobody uses."""

    def one(x, y, s, on):
        body, dark = (BRIGHT, SHADE) if on else (ink.light, ink.base)
        w = s * 0.8
        out = (
            f'<path d="M{x - w * 0.36:.1f} {y - s * 0.1:.1f}h{w * 0.72:.1f}l{w * 0.14:.1f} {s * 0.42:.1f}'
            f'h-{w:.1f}z" fill="{body}"/>'
            f'<path d="M{x - w * 0.5:.1f} {y - s * 0.12:.1f}q0 -{s * 0.2:.1f} {w * 0.5:.1f} -{s * 0.2:.1f}'
            f't{w * 0.5:.1f} {s * 0.2:.1f}h-{w * 0.24:.1f}v-{s * 0.05:.1f}h-{w * 0.52:.1f}v{s * 0.05:.1f}z" '
            f'fill="{body}"/>'
        )
        for r in range(3):
            for c in range(3):
                out += (
                    f'<circle cx="{x + (c - 1) * s * 0.12:.1f}" cy="{y + s * (0.03 + r * 0.09):.1f}" '
                    f'r="{s * 0.028:.1f}" fill="{dark}"/>'
                )
        return out

    return _svg(_many(one, everything, silent, 60, 0.85))


def wires(ink: Ink, callers: int, lit: int) -> str:
    """A bird on the telephone wires for each person who called out (up to 36), with some picked out."""
    n = min(max(callers, lit, 1), 36)
    on, lines = _spread(n, lit), 4 if n > 12 else 3
    out = _box(20, TOP - 4, 5, 200, ink.deep) + _box(185, TOP - 4, 5, 200, ink.deep)
    each, i = ceil(n / lines), 0
    for r in range(lines):
        y = TOP + 18 + r * (112 / lines)
        out += _box(8, y - 5, 29, 3, ink.deep, 1) + _box(173, y - 5, 29, 3, ink.deep, 1)
        line = f"M0 {y - 6:.1f}Q105 {y + 14:.1f} 210 {y - 6:.1f}"
        out += f'<path d="{line}" fill="none" stroke="{ink.deep}" stroke-width="1"/>'
        mine = min(each, n - i)
        for c in range(mine):
            x = 105 + (c - (mine - 1) / 2) * min(140 / each, 22) + (r % 2) * 6 - 3
            t = x / 210
            wire = (1 - t) ** 2 * (y - 6) + 2 * t * (1 - t) * (y + 14) + t * t * (y - 6)
            k = min(1.15, 140 / each / 15)
            body, wing = (BRIGHT, SHADE) if i in on else (ink.light, ink.mid)
            out += (
                f'<g transform="translate({x:.1f} {wire:.1f}) scale({k if (c + r) % 3 else -k:.2f} {k:.2f})">'
                f'<ellipse cx="0" cy="-5" rx="5" ry="5.600" fill="{body}"/>'
                f'<circle cx="3" cy="-11" r="3.200" fill="{body}"/>'
                f'<path d="M5.800 -11.800l3.400 1l-3.400 1.200z" fill="{SHADE}"/>'
                f'<path d="M-3 -7l-3.500 9l3 0l3 -6z" fill="{wing}"/>'
                f"</g>"
            )
            i += 1
    return _svg(out)
