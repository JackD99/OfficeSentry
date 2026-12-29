"""The pictures on a cover (``stories.py``), drawn here in the MSP's own colour, so there's nothing to fetch or
licence. Each fills A4 (210 by 297) behind the headline, leaves its top 115 mm clear, and has one bright colour: what
the headline is about. A picture that shows a number shows that number.
"""

from __future__ import annotations

from dataclasses import dataclass

from .branding import DEFAULT_ACCENT, HEX_RE, contrast, mix

BRIGHT, GLOW = "#f0b429", "#ffd778"


@dataclass(frozen=True)
class Ink:
    """Shades of the MSP's colour, dark enough for white words whatever the colour is."""

    deep: str
    base: str
    mid: str
    light: str


def ink(accent: str) -> Ink:
    base = accent if HEX_RE.match(accent) else DEFAULT_ACCENT
    while contrast("#ffffff", base) < 8.5:
        base = mix(base, "#000000", 0.08)
    return Ink(mix(base, "#000000", 0.5), base, mix(base, "#ffffff", 0.14), mix(base, "#ffffff", 0.3))


def _svg(body: str) -> str:
    return (
        f'<svg class="picture" viewBox="0 0 210 297" aria-hidden="true" xmlns="http://www.w3.org/2000/svg">{body}</svg>'
    )


def _box(x, y, w, h, fill, r=0.0, more="") -> str:
    return f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{r:.1f}" fill="{fill}"{more}/>'


def doors(ink: Ink, ajar: int) -> str:
    """A corridor of five doors with ``ajar`` of them open (more than five are all open)."""
    order = [3, 1, 4, 0, 2]
    wide = set(order[: min(ajar, 5)])
    out = _box(0, 225, 210, 72, ink.deep)
    for i in range(5):
        x = 16 + i * 37
        out += _box(x - 1.6, 128, 31.2, 97, mix(ink.deep, "#000000", 0.2))
        if i in wide:
            for step in range(12):  # light on the floor, fading: no gradient, which not every PDF engine draws
                y, spread = 225 + step * 3.4, step * 1.75
                shade = mix(GLOW, ink.deep, min(1, 0.22 + step * 0.07))
                out += (
                    f'<path d="M{x - spread * 0.7:.1f} {y:.1f}H{x + 28 + spread:.1f}'
                    f'l1.8 3.5H{x - spread * 0.7 - 1.2:.1f}z" fill="{shade}"/>'
                )
            out += _box(x, 130, 28, 95, GLOW) + f'<path d="M{x} 130l9 -4v103l-9 -4z" fill="#a87f24"/>'
        else:
            out += _box(x, 130, 28, 95, ink.light)
            for y, h in ((136, 34), (176, 42)):
                out += _box(x + 4, y, 20, h, "none", 0, f' stroke="{ink.base}" stroke-width="1"')
            out += f'<circle cx="{x + 24.6}" cy="180" r="1.3" fill="#ffffff"/>'
    return _svg(out)


ROWS = ((8, 30), (9, 33), (10, 36.5), (11, 40), (12, 44), (12, 48.5), (12, 53.5), (9, 59))
EMPTY = (
    (3, 4), (5, 5), (1, 3), (4, 8), (2, 7), (6, 2), (0, 5), (3, 9), (5, 10), (2, 2), (4, 1), (6, 7), (1, 8), (7, 3),
    (5, 3), (3, 10), (6, 4), (0, 1), (4, 6), (7, 5),
)  # fmt: skip


def seats(ink: Ink, empty: int) -> str:
    """A theatre from behind, with that many empty seats, up to twenty."""
    free, out, y = set(EMPTY[: min(empty, len(EMPTY))]), "", 150.0
    for r, (n, size) in enumerate(ROWS):
        w = size * 1.02 * 0.81
        step, near = w * 1.13, r / 7
        left = 105 - step * (n - 1) / 2 + (step * 0.25 if r % 2 else 0)
        for c in range(n):
            x, is_free = left + c * step, (r, c) in free
            if not is_free:
                shade = mix(ink.deep, "#000000", (0.1, 0.25, 0.4)[(r * 3 + c * 5) % 3])
                out += (
                    f'<circle cx="{x:.1f}" cy="{y - w * 0.42:.1f}" r="{w * 0.25:.1f}" fill="{shade}"/>'
                    f'<path d="M{x - w * 0.42:.1f} {y + w * 0.25:.1f}q0 -{w * 0.45:.1f} {w * 0.42:.1f} -{w * 0.45:.1f}'
                    f't{w * 0.42:.1f} {w * 0.45:.1f}z" fill="{shade}"/>'
                )
            back = BRIGHT if is_free else mix(ink.base, "#ffffff", 0.02 + near * 0.12)
            pad = "#dc9f1f" if is_free else mix(ink.base, "#000000", 0.16 - near * 0.1)
            out += _box(
                x - w * 0.46,
                y - w * (0.28 if is_free else 0.02),
                w * 0.92,
                w * (1.2 if is_free else 0.94),
                back,
                w * 0.2,
            )
            out += _box(x - w * 0.36, y - w * (0.18 if is_free else -0.1), w * 0.72, w * 0.7, pad, w * 0.12)
        y += size * 0.42
    return _svg(out)


def keys(ink: Ink) -> str:
    """A rack of hooks, each with a key, and one key in the light."""
    out = _box(0, 118, 210, 5, ink.deep)
    for r in range(3):
        for c in range(7):
            x, y, lit = 21 + c * 28, 132 + r * 56, (r, c) == (1, 4)
            shade = BRIGHT if lit else ink.light if (r + c) % 3 else ink.mid
            out += _box(x - 1, y - 5, 2, 8, ink.deep, 1)
            out += (
                f'<circle cx="{x}" cy="{y + 9}" r="7" fill="none" stroke="{shade}" stroke-width="3.6"/>'
                f'<path d="M{x - 1.8} {y + 16}h3.6v24h-3.6zM{x + 1.8} {y + 29}h5v3.4h-5z'
                f'M{x + 1.8} {y + 35}h3.6v3.4h-3.6z" fill="{shade}"/>'
            )
    return _svg(out)


def post(ink: Ink) -> str:
    """Envelopes going the same way, one of them out of the building."""
    out = ""
    spots = ((18, 214, 0), (52, 246, 0), (64, 190, 0), (100, 222, 0), (20, 164, 0), (112, 176, 0), (150, 138, 1))
    for x, y, lit in spots:
        paper, line = (GLOW, "#a87f24") if lit else (ink.light, ink.base)
        out += (
            f'<g transform="rotate(-14 {x + 22} {y + 14})">{_box(x, y, 44, 29, paper, 1.5)}'
            f'<path d="M{x + 1} {y + 1.5}l21 16l21 -16" fill="none" stroke="{line}" stroke-width="1.6"/></g>'
        )
    return _svg(out)


def laptops(ink: Ink, lit: int) -> str:
    """Nine laptops on a wall of desks, that many of them lit."""
    out, order = "", [4, 0, 8, 2, 6, 1, 5, 7, 3]
    on = set(order[: max(0, min(lit, 9))])
    for i in range(9):
        r, c = divmod(i, 3)
        x, y = 18 + c * 61, 122 + r * 52
        screen, frame = (GLOW, BRIGHT) if i in on else (ink.base, ink.light)
        out += _box(x, y, 48, 31, frame, 2.4) + _box(x + 2.4, y + 2.4, 43.2, 26.2, screen, 0.8)
        out += f'<path d="M{x - 5} {y + 32}h58l3 4.500h-64z" fill="{frame}"/>' + _box(0, y + 37, 210, 1.2, ink.deep)
    return _svg(out)


def shelves(ink: Ink, full: float) -> str:
    """Shelves of files, filled as far as the storage is. The free part is the bright one."""
    out, places, widths = "", [], (7, 5, 9, 6, 8, 5, 7, 10, 6, 7)
    for r in range(4):
        x, k = 14.0, r * 3
        while x < 190:
            w = widths[k % 10]
            if x + w > 196:
                break
            places.append((x, 124 + r * 40, w, 24 + (k * 7) % 8))
            x, k = x + w + 0.8, k + 1
    room = sum(p[2] for p in places) * full
    for n, (x, top, w, h) in enumerate(places):
        if room >= w * 0.5:
            shade = (ink.light, ink.mid, mix(ink.light, "#ffffff", 0.12), mix(ink.mid, ink.light, 0.5))[n % 4]
            out += _box(x, top + 33 - h, w, h, shade, 0.6) + _box(x + w / 2 - 1, top + 37 - h, 2, 6, ink.deep)
        else:
            out += _box(x - 0.4, top, w + 0.8, 33, GLOW)
        room -= w
    for r in range(4):
        out += _box(8, 157 + r * 40, 194, 3, ink.deep)
    return _svg(out)
