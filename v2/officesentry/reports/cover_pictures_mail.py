"""The pictures on the covers of the mail and domain reports. ``cover_pictures`` has the others, and the rules.

What a picture counts is all above 255 of its 297, because the foot of the cover is drawn over the rest."""

from __future__ import annotations

from math import ceil, cos, sin

from .branding import mix
from .cover_pictures import BRIGHT, GLOW, Ink, _box, _svg

LINE = "#a87f24"  # on something bright


def _envelope(x: float, y: float, w: float, paper: str, line: str) -> str:
    h = w * 0.66
    return _box(x, y, w, h, paper, w * 0.04) + (
        f'<path d="M{x + w * 0.03:.1f} {y + w * 0.05:.1f}l{w * 0.47:.1f} {w * 0.36:.1f}l{w * 0.47:.1f} -{w * 0.36:.1f}"'
        f' fill="none" stroke="{line}" stroke-width="{max(w * 0.035, 0.25):.2f}"/>'
    )


def _spread(n: int, of: int) -> set[int]:
    """``n`` places out of ``of``, spaced out so they don't look like a pattern."""
    order = sorted(range(of), key=lambda i: (i * 0.618034) % 1)
    return set(order[: max(0, min(n, of))])


def letters(ink: Ink, every: int, bright: int) -> str:
    """An envelope for every message there was, up to 900, with that many of them bright."""
    shown = max(1, min(every, 900))
    lit = _spread(bright if every <= 900 else round(bright / every * shown), shown)
    across = 4
    while ceil(shown / across) * 142 / across > 127:
        across += 1
    step = 186 / across
    out = ""
    for i in range(shown):
        r, c = divmod(i, across)
        colours = (GLOW, LINE) if i in lit else (ink.light if (r + c) % 2 else ink.mid, ink.base)
        out += _envelope(12 + c * step + step * 0.08, 128 + r * step * 0.76, step * 0.84, *colours)
    return _svg(out)


def leaving(ink: Ink, out_of: int) -> str:
    """A wall of letterboxes, with a bright envelope going out of that many of them, up to twelve."""
    out, lit = "", _spread(out_of, 12)
    for i in range(12):
        r, c = divmod(i, 4)
        x, y = 15 + c * 46, 130 + r * 42
        out += _box(x, y, 42, 37, ink.light if i in lit else ink.mid, 1.5) + _box(x + 7, y + 15, 28, 4.5, ink.deep, 2)
        out += _box(x + 14, y + 26, 14, 5, ink.base, 0.8)
        if i in lit:
            out += f'<g transform="rotate(-16 {x + 24} {y + 8})">{_envelope(x + 9, y - 6, 31, GLOW, LINE)}</g>'
    return _svg(out)


def stuffed(ink: Ink, full: int) -> str:
    """Pigeonholes with a few letters in each, and that many of them, up to twelve, full to the top."""
    out, lit = "", _spread(full, 12)
    for i in range(12):
        r, c = divmod(i, 4)
        x, y = 15 + c * 46, 128 + r * 43
        out += _box(x, y, 42, 39, ink.deep, 1)
        held = 10 if i in lit else 2 + (i * 5) % 4
        for k in range(held):
            shade = (GLOW, BRIGHT)[k % 2] if i in lit else (ink.light, ink.mid)[k % 2]
            out += _box(x + 3 + (k * 7) % 4, y + 35 - k * 3.5, 33, 2.9, shade, 0.5)
    return _svg(out)


def stacks(ink: Ink, sizes: list[float]) -> str:
    """A pile of letters for each month, as high as the mail there was, with the last one bright."""
    sizes = [s for s in sizes if s > 0][-8:] or [1]
    out, step = "", 180 / len(sizes)
    for i, size in enumerate(sizes):
        x, w = 15 + i * step + step * 0.1, step * 0.8
        for k in range(max(1, round(size / max(sizes) * 29))):
            now = i == len(sizes) - 1
            shade = (GLOW, BRIGHT)[k % 2] if now else (ink.light, ink.mid)[k % 2]
            out += _box(x + sin(k * 2.3 + i) * w * 0.025, 242 - k * 4.1, w, 3.5, shade, 0.5)
    return _svg(_box(0, 246, 210, 51, ink.deep) + out)


def drawers(ink: Ink, empty: int) -> str:
    """Filing cabinets, with that many of the top nine drawers pulled out and lit."""
    out, lit = "", _spread(empty, 9)
    for c in range(3):
        out += _box(14 + c * 62, 126, 58, 171, ink.deep, 2)
        for r in range(4):
            x, y, is_lit = 17 + c * 62, 130 + r * 41, r * 3 + c in lit
            if is_lit:
                out += _box(x + 5, y - 3, 42, 14, "#ffffff", 0.8) + _box(x + 7, y + 1, 42, 14, GLOW, 0.8)
                out += _box(x - 3, y + 9, 58, 30, BRIGHT, 1.2)
            else:
                out += _box(x, y, 52, 37, ink.light, 1.2)
            out += _box(x + 18, y + 17, 16, 7, "#ffffff", 0.8) + _box(x + 18, y + 29, 16, 2.4, ink.deep, 1.2)
    return _svg(out)


def logbook(ink: Ink, kept: bool) -> str:
    """An open visitors' book: every line filled in, or none of them."""
    out = _box(14, 134, 182, 132, ink.deep, 3)
    for side in (0, 1):
        x = 19 + side * 87
        out += _box(x, 130, 85, 130, "#ffffff", 1.5)
        for k in range(12):
            y = 144 + k * 9.4
            out += _box(x + 7, y + 3.4, 71, 0.5, mix(ink.light, "#ffffff", 0.6))
            if kept:
                last = side == 1 and k == 11
                shade = BRIGHT if last else ink.mid
                out += _box(x + 7, y - 0.8, 16, 2.8, shade, 1) + _box(
                    x + 28, y - 0.8, 24 + (k * 11) % 22, 2.8, shade, 1
                )
    return _svg(out + _box(103.5, 130, 3, 130, ink.light))


def pile(ink: Ink, held: int) -> str:
    """Behind bars, parcels that were held, with up to eight of them bright: the ones somebody is waiting for."""
    out, lit = "", _spread(held, 18)
    for i in range(18):
        r, c = divmod(i, 6)
        x, y = 16 + c * 31, 130 + r * 42
        w, h = 24 + (i * 7) % 5, 24 + (i * 5) % 11
        paper, tape = (GLOW, LINE) if i in lit else (ink.light if i % 2 else ink.mid, ink.base)
        out += _box(x, y + 38 - h, w, h, paper, 1) + _box(x + w / 2 - 1.5, y + 38 - h, 3, h, tape)
    for r in range(3):
        out += _box(8, 168 + r * 42, 194, 3, ink.deep)
    for c in range(11):
        out += _box(9 + c * 19, 122, 2, 175, ink.deep, 1)
    return _svg(out + _box(4, 121, 202, 4, ink.deep, 1))


def notices(ink: Ink, up: int, old: int) -> str:
    """Desks' door signs: ``up`` of them say somebody is away, and ``old`` of those are bright."""
    shown = max(1, min(up, 9))
    out, across = "", 3 if shown > 4 else min(shown, 2)
    size = 130.0 if shown == 1 else 176 / across - 8
    left, down = (210 - across * (size + 8) + 8) / 2, min(size * 0.52, 60 if shown <= 2 else 44)
    for i in range(shown):
        r, c = divmod(i, across)
        x, y = left + c * (size + 8), 140 + r * (down + 14)
        paper, line = (GLOW, LINE) if i < old else (ink.light, ink.base)
        out += f'<path d="M{x + size * 0.2:.1f} {y:.1f}L{x + size / 2:.1f} {y - 9:.1f}L{x + size * 0.8:.1f} {y:.1f}"'
        out += f' fill="none" stroke="{ink.deep}" stroke-width="1.4"/>' + _box(x, y, size, down, paper, 2)
        for k, share in enumerate((0.6, 0.76, 0.4)):
            out += _box(x + size * (1 - share) / 2, y + down * (0.24 + k * 0.22), size * share, down * 0.08, line, 1)
    return _svg(out)


def badges(ink: Ink, every: int, blank: int) -> str:
    """A name badge for each list, up to sixteen, with nobody's name on that many of them."""
    shown = max(1, min(every, 16))
    lit = _spread(blank if every <= 16 else round(blank / every * 16), shown)
    across = 2 if shown <= 4 else 3 if shown <= 9 else 4
    size, down = 186 / across - 6, ceil(shown / across)
    high = min(size * 0.52, 126 / down - 7)
    out = ""
    for i in range(shown):
        r, c = divmod(i, across)
        x, y = 12 + c * (size + 6), 128 + r * (high + 7)
        paper, line = (GLOW, LINE) if i in lit else (ink.light, "#ffffff")
        out += _box(x, y, size, high, paper, 2.5) + _box(x + size * 0.42, y + high * 0.07, size * 0.16, 2, ink.deep, 1)
        if i in lit:
            out += f'<path d="M{x + size * 0.2:.1f} {y + high * 0.62:.1f}h{size * 0.6:.1f}" stroke="{line}"'
            out += ' stroke-width="0.9" stroke-dasharray="3 2.4" fill="none"/>'
        else:
            out += (
                f'<circle cx="{x + size * 0.23:.1f}" cy="{y + high * 0.42:.1f}" r="{high * 0.12:.1f}" fill="{line}"/>'
            )
            out += _box(x + size * 0.13, y + high * 0.58, size * 0.2, high * 0.2, line, high * 0.09)
            out += _box(x + size * 0.45, y + high * 0.36, size * 0.42, high * 0.12, line, 1)
            out += _box(x + size * 0.45, y + high * 0.58, size * 0.28, high * 0.1, ink.mid, 1)
    return _svg(out)


def fence(ink: Ink, gaps: int) -> str:
    """A fence of fifteen boards with that many missing, and light coming through."""
    out, gone = _box(0, 238, 210, 59, ink.deep), _spread(min(gaps, 8), 13)
    for i in range(15):
        x = 1.5 + i * 14
        if i - 1 in gone:
            out += _box(x - 0.5, 136, 13.5, 103, GLOW)
            out += f'<path d="M{x - 0.5} 239h13.5l5 20h-23.500z" fill="{mix(GLOW, ink.deep, 0.35)}"/>'
        else:
            out += f'<path d="M{x} 238V134l6 -8l6 8v104z" fill="{ink.light if i % 2 else ink.mid}"/>'
    return _svg(out + _box(0, 156, 210, 5, ink.base) + _box(0, 212, 210, 5, ink.base))


def seals(ink: Ink, every: int, sealed: int) -> str:
    """A letter for each domain, up to nine: sealed with wax, or bright and not sealed."""
    shown = max(1, min(every, 9))
    good = sealed if every <= 9 else round(sealed / every * 9)
    across = 1 if shown <= 2 else 2 if shown <= 4 else 3
    size = 120 if shown == 1 else 88 if shown == 2 else 186 / across - 8
    left = (210 - across * (size + 8) + 8) / 2
    out = ""
    for i in range(shown):
        r, c = divmod(i, across)
        x, y, ok = left + c * (size + 8), (150 if shown == 1 else 128) + r * (size * 0.66 + 8), i < good
        out += _envelope(x, y, size, *((ink.light, ink.base) if ok else (GLOW, LINE)))
        if ok:
            cx, cy, wax = x + size / 2, y + size * 0.42, size * 0.09
            edge = "".join(
                f'<circle cx="{cx + cos(k * 0.785) * wax * 0.8:.1f}" cy="{cy + sin(k * 0.785) * wax * 0.8:.1f}" '
                f'r="{wax * 0.42:.1f}" fill="#ffffff"/>'
                for k in range(8)
            )
            out += edge + f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{wax:.1f}" fill="#ffffff"/>'
            out += f'<path d="M{cx - wax * 0.45:.1f} {cy:.1f}l{wax * 0.35:.1f} {wax * 0.4:.1f}l{wax * 0.6:.1f} '
            out += f'-{wax * 0.75:.1f}" fill="none" stroke="{ink.base}" stroke-width="{wax * 0.2:.1f}"/>'
    return _svg(out)


def shops(ink: Ink, every: int, due: int) -> str:
    """A street with a shop for each domain name, up to six, and the signs that need somebody lit."""
    shown = max(1, min(every, 6))
    out, step = _box(0, 240, 210, 57, ink.deep), 210 / shown
    for i in range(shown):
        x, w, top = i * step + 3, step - 6, 134 + (i * 17) % 20
        sign = GLOW if i < due else ink.light
        out += _box(x, top, w, 240 - top, ink.mid) + _box(x - 1.5, top - 4, w + 3, 5, ink.deep)
        out += _box(x + w * 0.06, top + 12, w * 0.88, 17, sign, 1.5)
        out += _box(x + w * 0.22, top + 19, w * 0.56, 3, LINE if i < due else "#ffffff", 1.5)
        for k in range(6):
            shade = "#ffffff" if k % 2 else ink.light
            out += f'<path d="M{x + w * (0.06 + k * 0.1467):.1f} {top + 36}h{w * 0.1467:.1f}v9'
            out += f'q-{w * 0.073:.1f} 5 -{w * 0.1467:.1f} 0z" fill="{shade}"/>'
        out += _box(x + w * 0.08, top + 53, w * 0.5, 240 - top - 62, ink.base, 1)
        out += _box(x + w * 0.66, top + 53, w * 0.26, 240 - top - 53, ink.deep, 1)
    return _svg(out)


def rack(ink: Ink, lit: int) -> str:
    """A rack of keys, with that many of them bright, up to fourteen."""
    out, on = _box(0, 118, 210, 5, ink.deep), _spread(lit, 14)
    for i in range(21):
        r, c = divmod(i, 7)
        x, y = 21 + c * 28, 131 + r * 54
        shade = BRIGHT if i in on else ink.light if (r + c) % 3 else ink.mid
        out += _box(x - 1, y - 5, 2, 8, ink.deep, 1)
        out += f'<circle cx="{x}" cy="{y + 9}" r="7" fill="none" stroke="{shade}" stroke-width="3.600"/>'
        out += _box(x - 1.8, y + 16, 3.6, 24, shade) + _box(x + 1.8, y + 29, 5, 3.4, shade)
        out += _box(x + 1.8, y + 35, 3.6, 3.4, shade)
    return _svg(out)
