"""Small server-side SVG charts. They render identically in the browser and in PDFs."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from html import escape
from itertools import pairwise

# Presentation attributes for renderers without CSS (WeasyPrint's SVG, image
# viewers). In the browser, report.css overrides them for dark mode.
GRID = 'stroke="#e3e6eb" stroke-width="1"'
AXIS = 'fill="#5d6676" font-size="11" font-family="Source Sans 3, sans-serif"'
SERIES = 'fill="none" stroke="#2a78d6" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"'
END = 'fill="#2a78d6" stroke="#ffffff" stroke-width="2"'
VALUE = 'fill="#1d2330" font-size="12" font-weight="700" font-family="Source Sans 3, sans-serif"'
COUNT = 'fill="#5d6676" font-size="9" font-family="Source Sans 3, sans-serif"'


def line_chart(
    points: list[tuple[date, float]],
    *,
    label: str,
    unit: str = "%",
    y_max: float | None = 100,
    width: int = 640,
    height: int = 180,
    forecast: list[tuple[date, float]] | None = None,
    limit: tuple[float, str] | None = None,
    show: Callable[[float], str] | None = None,
) -> str:
    """Single-series line chart (no legend: the caller's heading names the series).

    Thin 2px line, recessive grid, a labelled end point, and a strip per point
    with a <title> for hover. Colours are attributes for PDF rendering; CSS classes
    restyle them in the browser (dark mode).

    ``forecast`` continues the line, dashed, from the last point (where it's
    heading at the current rate) over a tinted, named part of the plot, and
    ``limit`` is ``(value, label)`` for a ceiling such as the storage quota,
    drawn as a labelled line. ``show`` words a value ("38.2 GB" on an axis in
    TB, which would round it to nothing); the axis keeps ``unit``.
    """
    if len(points) < 2:
        return ""
    forecast = [p for p in forecast or [] if p[0] > points[-1][0]]
    words = show or (lambda v: f"{v:g}{unit}")
    pad_l, pad_r, pad_t, pad_b = 44, 56, 12, 24
    w, h = width - pad_l - pad_r, height - pad_t - pad_b
    xs = [p[0].toordinal() for p in points]
    x0, x1 = min(xs), max([*xs, *(d.toordinal() for d, _ in forecast)])
    values = [p[1] for p in points]
    every = values + [v for _, v in forecast] + ([limit[0]] if limit else [])
    top = y_max if y_max is not None else max(every) * 1.1 or 1
    top = max(top, max(every))

    def px(x):
        return pad_l + (w * (x - x0) / (x1 - x0) if x1 != x0 else w)

    def py(v):
        return pad_t + h - h * v / top

    parts = [
        f'<svg class="chart line" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="{escape(label)}" xmlns="http://www.w3.org/2000/svg">'
    ]
    for frac in (0, 0.5, 1):
        y = py(top * frac)
        parts.append(f'<line class="grid" x1="{pad_l}" x2="{pad_l + w}" y1="{y:.1f}" y2="{y:.1f}" {GRID}/>')
        parts.append(
            f'<text class="axis" x="{pad_l - 6}" y="{y + 4:.1f}" text-anchor="end" {AXIS}>'
            f"{top * frac:.0f}{escape(unit)}</text>"
        )
    if forecast:  # where measuring stops, named, so the projection never reads as history
        edge, right = px(xs[-1]), px(x1)
        low = max(values[-1], forecast[-1][1]) < top / 2  # the words go where the dashed line isn't
        parts.append(
            f'<rect class="ahead" x="{edge:.1f}" y="{pad_t}" width="{right - edge:.1f}" height="{h}" '
            f'fill="#5d6676" fill-opacity="0.07"/>'
            f'<line class="edge" x1="{edge:.1f}" x2="{edge:.1f}" y1="{pad_t}" y2="{pad_t + h}" '
            f'stroke="#5d6676" stroke-width="1"/>'
            f'<text class="axis" x="{right - 6:.1f}" y="{pad_t + h * 0.3 if low else pad_t + h - 8:.1f}" '
            f'text-anchor="end" {AXIS}>Forecast</text>'
        )
    end_day = forecast[-1][0] if forecast else points[-1][0]
    for d, anchor in ((points[0][0], "start"), (end_day, "end")):
        parts.append(
            f'<text class="axis" x="{px(d.toordinal()):.1f}" y="{height - 6}" text-anchor="{anchor}" {AXIS}>'
            f"{d.day} {d:%b %Y}</text>"
        )
    if limit:
        y = py(limit[0])
        parts.append(
            f'<line class="limit" x1="{pad_l}" x2="{pad_l + w}" y1="{y:.1f}" y2="{y:.1f}" '
            f'stroke="#5d6676" stroke-width="1"/>'
        )
        parts.append(f'<text class="axis" x="{pad_l + 4}" y="{y - 4:.1f}" {AXIS}>{escape(limit[1])}</text>')
    path = " ".join(
        f"{'M' if i == 0 else 'L'}{px(x):.1f},{py(v):.1f}" for i, (x, v) in enumerate(zip(xs, values, strict=True))
    )
    base = py(0)
    parts.append(
        f'<path class="area" d="{path} L{px(xs[-1]):.1f},{base:.1f} L{px(xs[0]):.1f},{base:.1f} Z" '
        f'fill="#2a78d6" fill-opacity="0.08" stroke="none"/>'
    )
    parts.append(f'<path class="series" d="{path}" {SERIES}/>')
    if forecast:
        ahead = " ".join(f"L{px(d.toordinal()):.1f},{py(v):.1f}" for d, v in forecast)
        parts.append(
            f'<path class="forecast" d="M{px(xs[-1]):.1f},{py(values[-1]):.1f} {ahead}" {SERIES} '
            f'stroke-dasharray="5 4"/>'
        )
        d, v = forecast[-1]
        parts.append(
            f'<circle class="hit" cx="{px(d.toordinal()):.1f}" cy="{py(v):.1f}" r="6" fill="#2a78d6" '
            f'fill-opacity="0"><title>Forecast for {d.day} {d:%b %Y}: {escape(words(v))}</title></circle>'
        )
    # Each point owns the strip of the plot nearest to it, so strips never overlap however close the days are and
    # the day named on hover is the day a click opens. The outer strips stop just past the first and last points,
    # so nothing in a forecast reads as a day that can be opened. data-day: on a page, app.js opens that day.
    mids = [(px(a) + px(b)) / 2 for a, b in zip(xs, xs[1:], strict=False)]
    for (d, v), x, left, right in zip(points, xs, [px(x0) - 6, *mids], [*mids, px(xs[-1]) + 6], strict=True):
        text = escape(words(v))
        parts.append(
            f'<rect class="hit" x="{left:.2f}" y="{pad_t}" width="{right - left:.2f}" height="{h}" fill="#000" '
            f'fill-opacity="0" data-day="{d.isoformat()}" data-at="{px(x):.2f},{py(v):.1f}" data-value="{text}">'
            f"<title>{d.day} {d:%b %Y}: {text}</title></rect>"
        )
    last_x, last_v = px(xs[-1]), values[-1]
    parts.append(f'<circle class="end" cx="{last_x:.1f}" cy="{py(last_v):.1f}" r="4" {END}/>')
    if forecast:  # beside the line's end, under the dashed line unless that is too near the bottom, with its day
        y = py(last_v) + 18
        y = y if y < base - 4 else py(last_v) - 12
        x, side = (last_x + 7, "start") if last_x < pad_l + w * 0.6 else (last_x - 7, "end")
        d = points[-1][0]
        parts.append(
            f'<text class="value" x="{x:.1f}" y="{y:.1f}" text-anchor="{side}" {VALUE}>'
            f"{escape(words(last_v))} on {d.day} {d:%b %Y}</text>"
        )
    else:
        parts.append(
            f'<text class="value" x="{last_x + 8:.1f}" y="{py(last_v) + 4:.1f}" {VALUE}>{escape(words(last_v))}</text>'
        )
    parts.append("</svg>")
    return "".join(parts)


def chart_views(views: list[tuple[str, str, str]], *, label: str) -> str:
    """One chart drawn more than one way, ``(key, name, svg)``, with a choice between them (the first to start
    with). The choice is a row of radio buttons and CSS, so it works without a script; a PDF shows the last
    view, which carries everything the others do."""
    name = "view-" + "".join(c if c.isalnum() else "-" for c in label.lower())
    out = [f'<div class="chart-views"><div class="seg sm" role="radiogroup" aria-label="{escape(label)}">']
    for i, (key, title, _) in enumerate(views):
        out.append(
            f'<label><input type="radio" name="{name}" value="{escape(key)}"{" checked" if not i else ""}>'
            f"<span>{escape(title)}</span></label>"
        )
    out.append("</div>")
    out += [f'<div class="chart-view view-{escape(key)}">{svg}</div>' for key, _, svg in views]
    out.append("</div>")
    return "".join(out)


# Status fills shared by severity and answer bars. Mid-tone steps that read on
# white paper and on the dark report surface; always shown with a text label.
STATUS_FILL = {
    "critical": "#d03b3b",
    "high": "#ec835a",
    "medium": "#fab219",
    "low": "#98a2b3",
    "info": "#c4cad4",
    "ok": "#0ca30c",
    "none": "#c4cad4",
}
TRACK = "#e8ebf0"


def stacked_bar(segments: list[tuple[str, float, str]], *, label: str, width: int = 640, height: int = 12) -> str:
    """One horizontal bar split into labelled parts, e.g. checks by severity.

    ``segments`` are ``(label, value, status)`` where status keys ``STATUS_FILL``.
    Parts are separated by a 2px gap; the caller prints the legend as text, so
    colour never carries the meaning alone.
    """
    parts = [
        f'<svg class="bar" viewBox="0 0 {width} {height}" preserveAspectRatio="none" role="img" '
        f'aria-label="{escape(label)}" xmlns="http://www.w3.org/2000/svg">'
    ]
    shown = [(name, value, status) for name, value, status in segments if value > 0]
    total = sum(v for _, v, _ in shown)
    if not total:
        parts.append(
            f'<rect class="track" x="0" y="0" width="{width}" height="{height}" rx="{height / 2}" '
            f'fill="{TRACK}"/></svg>'
        )
        return "".join(parts)
    gap = 2
    usable = width - gap * (len(shown) - 1)
    x = 0.0
    for name, value, status in shown:
        w = max(usable * value / total, 4)
        fill = STATUS_FILL.get(status, STATUS_FILL["none"])
        parts.append(
            f'<rect class="seg seg-{escape(status)}" x="{x:.1f}" y="0" width="{w:.1f}" height="{height}" '
            f'rx="3" fill="{fill}"><title>{escape(name)}: {value:g}</title></rect>'
        )
        x += w + gap
    parts.append("</svg>")
    return "".join(parts)


def meter(
    value: float | None, *, maximum: float = 100, color: str = "#2a78d6", width: int = 200, height: int = 6
) -> str:
    """A thin progress bar for a percentage KPI."""
    if value is None:
        return ""
    frac = max(0.0, min(1.0, value / maximum if maximum else 0))
    r = height / 2
    fill = (
        f'<rect class="fill" x="0" y="0" width="{max(width * frac, height):.1f}" height="{height}" rx="{r}" '
        f'fill="{escape(color)}"/>'
        if frac
        else ""
    )
    return (
        f'<svg class="meter" viewBox="0 0 {width} {height}" preserveAspectRatio="none" aria-hidden="true" '
        f'xmlns="http://www.w3.org/2000/svg"><rect class="track" x="0" y="0" width="{width}" height="{height}" '
        f'rx="{r}" fill="{TRACK}"/>{fill}</svg>'
    )


def _nice(value: float) -> float:
    """The smallest 1, 2 or 5 times a power of ten at or above ``value``."""
    if value <= 0:
        return 1
    step = 10 ** (len(str(int(value))) - 1)
    for m in (1, 2, 5, 10):
        if value <= m * step:
            return m * step
    return 10 * step


def daily_bars(
    days: list[tuple[date, int | None, int | None, str]], *, label: str, width: int = 720, height: int = 180
) -> str:
    """A column per day, stacked: ``(day, good, bad, hover text)``, oldest first. ``None`` marks a day there's
    no data for, drawn as a faint track so it doesn't read as zero.

    Two series (good in the accent colour at the base, bad in the failure colour on top) with a 2px gap
    between them and between days. The caller prints the legend as text. Each day's hover text is a
    <title> on a full-height target, wider than the bars.
    """
    if not days:
        return ""
    pad_l, pad_r, pad_t, pad_b = 44, 8, 10, 24
    w, h = width - pad_l - pad_r, height - pad_t - pad_b
    top = _nice(max(((a or 0) + (b or 0) for _, a, b, _ in days), default=0))
    slot = w / len(days)
    bar = max(slot - 2, 1)

    def py(v):
        return pad_t + h - h * v / top

    parts = [
        f'<svg class="chart bars" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="{escape(label)}" xmlns="http://www.w3.org/2000/svg">'
    ]
    for frac in (0, 0.5, 1):
        y = py(top * frac)
        parts.append(f'<line class="grid" x1="{pad_l}" x2="{pad_l + w}" y1="{y:.1f}" y2="{y:.1f}" {GRID}/>')
        parts.append(
            f'<text class="axis" x="{pad_l - 6}" y="{y + 4:.1f}" text-anchor="end" {AXIS}>{top * frac:,.0f}</text>'
        )
    for i, anchor in ((0, "start"), (len(days) // 2, "middle"), (len(days) - 1, "end")):
        d = days[i][0]
        x = pad_l + slot * i + (slot / 2 if anchor == "middle" else (0 if anchor == "start" else slot))
        parts.append(
            f'<text class="axis" x="{x:.1f}" y="{height - 6}" text-anchor="{anchor}" {AXIS}>{d.day} {d:%b}</text>'
        )
    base = py(0)
    for i, (d, good, bad, text) in enumerate(days):
        x = pad_l + slot * i + 1
        if good is None and bad is None:
            parts.append(
                f'<rect class="nodata" x="{x:.1f}" y="{base - 3:.1f}" width="{bar:.1f}" height="3" fill="{TRACK}"/>'
            )
        else:
            y = base
            for value, cls, fill in ((good or 0, "good", "#2a78d6"), (bad or 0, "bad", STATUS_FILL["critical"])):
                if not value:
                    continue
                size = max(h * value / top, 2)
                parts.append(
                    f'<rect class="{cls}" x="{x:.1f}" y="{y - size:.1f}" width="{bar:.1f}" '
                    f'height="{size:.1f}" rx="{min(1.5, bar / 4):.1f}" fill="{fill}"/>'
                )
                y -= size + 2
        day = "" if good is None and bad is None else f' data-day="{d.isoformat()}"'  # opens the day on a page
        parts.append(
            f'<rect class="hit" x="{pad_l + slot * i:.1f}" y="{pad_t}" width="{slot:.1f}" height="{h}" '
            f'fill="#000" fill-opacity="0"{day}><title>{escape(text)}</title></rect>'
        )
    parts.append("</svg>")
    return "".join(parts)


def month_columns(
    months: list[tuple[date, int | None, int | None]],
    *,
    label: str,
    series: tuple[str, str] = ("New", "Fixed"),
    width: int = 640,
    height: int = 170,
) -> str:
    """Two columns per month, side by side: ``(first day of the month, first, second)``, oldest first, such as
    findings found and fixed. ``None`` marks a month there's no data for, drawn as a faint track so it doesn't
    read as zero. The first series is orange (tone 2), the second blue (tone 1), and each column carries its
    count above it, so neither is read by colour alone; the caller prints the legend as text.
    """
    if not months:
        return ""
    pad_l, pad_r, pad_t, pad_b = 36, 4, 18, 22
    w, h = width - pad_l - pad_r, height - pad_t - pad_b
    top = _nice(max((max(a or 0, b or 0) for _, a, b in months), default=0))
    slot = w / len(months)
    col = min(slot * 0.32, 18)
    gap = 2

    def py(v):
        return pad_t + h - h * v / top

    parts = [
        f'<svg class="chart month-columns" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="{escape(label)}" xmlns="http://www.w3.org/2000/svg">'
    ]
    for frac in (0, 0.5, 1):
        y = py(top * frac)
        parts.append(f'<line class="grid" x1="{pad_l}" x2="{pad_l + w}" y1="{y:.1f}" y2="{y:.1f}" {GRID}/>')
        parts.append(
            f'<text class="axis" x="{pad_l - 6}" y="{y + 4:.1f}" text-anchor="end" {AXIS}>{top * frac:,.0f}</text>'
        )
    base = py(0)
    fills = (("tone-2", TONE_FILL["2"]), ("tone-1", TONE_FILL["1"]))
    for i, (month, first, second) in enumerate(months):
        mid = pad_l + slot * i + slot / 2
        # The first month and each January carry the year in full: "May 26" reads as a date.
        name = f"{month:%b}" if i and month.month != 1 else f"{month:%b %Y}"
        parts.append(f'<text class="axis" x="{mid:.1f}" y="{height - 6}" text-anchor="middle" {AXIS}>{name}</text>')
        if first is None and second is None:
            parts.append(
                f'<rect class="nodata" x="{mid - col - gap / 2:.1f}" y="{base - 3:.1f}" width="{2 * col + gap:.1f}" '
                f'height="3" fill="{TRACK}"><title>{month:%B %Y}: no data yet</title></rect>'
            )
            continue
        for j, value in enumerate((first, second)):
            x = mid - col - gap / 2 if j == 0 else mid + gap / 2
            cls, fill = fills[j]
            value = value or 0
            size = max(h * value / top, 1.5) if value else 0
            if size:
                parts.append(
                    f'<rect class="part {cls}" x="{x:.1f}" y="{base - size:.1f}" width="{col:.1f}" '
                    f'height="{size:.1f}" rx="1.5" fill="{fill}"/>'
                )
            parts.append(
                f'<text class="count" x="{x + col / 2:.1f}" y="{base - size - 3:.1f}" text-anchor="middle" '
                f"{COUNT}>{value}</text>"
            )
        parts.append(
            f'<rect class="hit" x="{pad_l + slot * i:.1f}" y="{pad_t}" width="{slot:.1f}" height="{h}" '
            f'fill="#000" fill-opacity="0"><title>{month:%B %Y}: {first or 0} {series[0].lower()}, '
            f"{second or 0} {series[1].lower()}</title></rect>"
        )
    parts.append("</svg>")
    return "".join(parts)


# -- Bars that open their rows, sparklines and forecasts ---------------------------------------------

# Series fills, in a fixed order (never cycled): the chart blue, then orange and aqua from the same validated
# categorical palette (tokens --chart-series, --chart-2, --chart-3), and the failure red for a series that
# counts failures. A chart has three series at most, always with a text legend.
TONE_FILL = {
    "1": "#2a78d6",
    "2": "#eb6834",
    "3": "#1baf7a",
    "bad": STATUS_FILL["critical"],
    "muted": STATUS_FILL["low"],
}


@dataclass
class Bar:
    """One bar of ``bars()``: a category, its value per series, and the rows it opens."""

    label: str
    values: list[float]
    text: str  # the total as people read it ("409", "242.5 GB")
    href: str = ""  # the table filtered to this category; "" for "Other" and in PDFs
    active: bool = False  # the table is filtered to this category now
    detail: str = ""  # hover text: each series' value


def bars(items: list[Bar], *, label: str, series: list[tuple[str, str]] | None = None, title: str = "") -> str:
    """Ranked horizontal bars, one per category, each a link to the rows behind it.

    Text (labels, values, legend) is HTML so it stays readable at any width and in the PDF; each bar is a
    small SVG whose parts are percentages of the longest bar, so it scales without distorting. ``series``
    is ``[(name, tone)]`` for stacked parts (tones key ``TONE_FILL``); one series needs no legend, since the
    chart's ``title`` names it. Parts are split by a 2px gap in the surface colour.
    """
    if not items:
        return ""
    series = series or [("", "1")]
    top = max((sum(b.values) for b in items), default=0) or 1
    out = [f'<figure class="barchart" aria-label="{escape(label)}">']
    if title or len(series) > 1:
        out.append("<figcaption>" + (f'<span class="chart-title">{escape(title)}</span>' if title else ""))
    if len(series) > 1:
        out.append(
            '<span class="legend">'
            + "".join(f'<span><i class="sw tone-{escape(tone)}"></i>{escape(name)}</span>' for name, tone in series)
            + "</span>"
        )
    if title or len(series) > 1:
        out.append("</figcaption>")
    out.append('<ol class="bars">')
    for b in items:
        width = 100 * sum(b.values) / top
        svg = ['<svg class="bar-track" width="100%" height="10" aria-hidden="true" xmlns="http://www.w3.org/2000/svg">']
        x = 0.0
        for value, (_, tone) in zip(b.values, series, strict=False):
            if value <= 0:
                continue
            w = 100 * value / top
            if x:  # the surface gap before every part after the first
                svg.append(f'<rect class="gap" x="{x:.2f}%" y="0" width="2" height="10" fill="#ffffff"/>')
            svg.append(
                f'<rect class="part tone-{escape(tone)}" x="{x:.2f}%" y="0" width="{max(w, 0.4):.2f}%" '
                f'height="10" rx="2" fill="{TONE_FILL.get(tone, TONE_FILL["1"])}"/>'
            )
            x += w
        if not width:
            svg.append('<rect class="zero" x="0" y="4" width="2" height="2" fill="#c4cad4"/>')
        svg.append("</svg>")
        body = (
            f'<span class="bar-label">{escape(b.label)}</span>{"".join(svg)}'
            f'<span class="bar-value">{escape(b.text)}</span>'
        )
        title = escape(b.detail or f"{b.label}: {b.text}")
        if b.href:
            hint = "show every row" if b.active else "show these rows"
            current = ' aria-current="true"' if b.active else ""  # the bar the table is filtered to
            out.append(
                f'<li><a class="bar{" on" if b.active else ""}" href="{escape(b.href)}" data-view'
                f'{current} title="{title}. Click to {hint}.">'
                f"{body}</a></li>"
            )
        else:
            out.append(f'<li><div class="bar" title="{title}">{body}</div></li>')
    out.append("</ol></figure>")
    return "".join(out)


def sparkline(values: list[float], *, label: str, width: int = 72, height: int = 22, steps: bool = False) -> str:
    """A small trend line for a headline figure: a muted line with the latest point in the accent colour.

    It isn't coloured good or bad: the shape is the message and the figure beside it says the value. Fewer
    than three points draw nothing. ``label`` (the <title> and accessible name) should say the range. With ``steps`` it
    keeps each value until the next, as a count does, and as the graph it opens is drawn.
    """
    if len(values) < 3:
        return ""
    lo, hi = min(values), max(values)
    # A small wobble shouldn't fill the height: the range is at least a fifth of the largest value.
    floor = 0.2 * max(abs(lo), abs(hi))
    if hi - lo < floor:
        mid = (hi + lo) / 2
        lo, hi = mid - floor / 2, mid + floor / 2
    span = (hi - lo) or 1
    pad = 3

    def py(v):
        return pad + (height - 2 * pad) * (1 - (v - lo) / span) if hi != lo else height / 2

    step = (width - 2 * pad) / (len(values) - 1)
    spots = [(pad + step * i, py(v)) for i, v in enumerate(values)]
    if steps:
        corners = [(x, before[1]) for before, (x, _) in pairwise(spots)]
        spots = [spots[0], *(spot for pair in zip(corners, spots[1:], strict=True) for spot in pair)]
    path = " ".join(f"{'L' if i else 'M'}{x:.1f},{y:.1f}" for i, (x, y) in enumerate(spots))
    first, last = values[0], values[-1]
    direction = "flat" if first == last else ("up" if last > first else "down")
    return (
        f'<svg class="spark spark-{direction}" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        f'role="img" aria-label="{escape(label)}" xmlns="http://www.w3.org/2000/svg"><title>{escape(label)}</title>'
        f'<path class="spark-line" d="{path}" fill="none" stroke="#98a2b3" stroke-width="1.5" '
        f'stroke-linejoin="round" stroke-linecap="round"/>'
        f'<circle class="spark-end" cx="{pad + step * (len(values) - 1):.1f}" cy="{py(last):.1f}" r="2.5" '
        f'fill="#2a78d6"/></svg>'
    )


def month_line(
    months: list[date], values: list[float | None], *, label: str, unit: str = "", width: int = 300, height: int = 48
) -> str:
    """A sparkline with a tick per month: one value at each month's end, oldest first, ``None`` where nothing
    was captured. The line breaks at a gap rather than bridging it, and a month on its own is a dot. The
    latest point is in the accent colour and each month has a <title> for hover. Fewer than two values draw
    nothing (the caller says there isn't enough history yet).
    """
    known = [v for v in values if v is not None]
    if len(known) < 2 or len(months) != len(values):
        return ""
    lo, hi = min(known), max(known)
    floor = 0.2 * max(abs(lo), abs(hi))  # a small wobble shouldn't fill the height (as ``sparkline``)
    if hi - lo < floor:
        mid = (hi + lo) / 2
        lo, hi = mid - floor / 2, mid + floor / 2
    span = (hi - lo) or 1
    pad_x, pad_t, pad_b = 4, 5, 9  # room for the end dot, and the month ticks under the line
    step = (width - 2 * pad_x) / max(len(values) - 1, 1)

    def px(i):
        return pad_x + step * i

    def py(v):
        return pad_t + (height - pad_t - pad_b) * (1 - (v - lo) / span)

    parts = [
        f'<svg class="spark trend" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="{escape(label)}" xmlns="http://www.w3.org/2000/svg"><title>{escape(label)}</title>'
    ]
    tick_top, tick_bottom = height - pad_b + 3, height - 1
    for i, m in enumerate(months):
        tall = m.month == 1  # January's tick is taller, so a year boundary shows without a label
        parts.append(
            f'<line class="spark-tick" x1="{px(i):.1f}" x2="{px(i):.1f}" y1="{tick_top - (2 if tall else 0)}" '
            f'y2="{tick_bottom}" {GRID}/>'
        )
    run: list[tuple[int, float]] = []
    runs: list[list[tuple[int, float]]] = []
    for i, v in enumerate(values):
        if v is None:
            if run:
                runs.append(run)
            run = []
        else:
            run.append((i, v))
    if run:
        runs.append(run)
    for run in runs:
        if len(run) == 1:
            i, v = run[0]
            parts.append(f'<circle class="spark-dot" cx="{px(i):.1f}" cy="{py(v):.1f}" r="1.5" fill="#98a2b3"/>')
            continue
        path = " ".join(f"{'M' if n == 0 else 'L'}{px(i):.1f},{py(v):.1f}" for n, (i, v) in enumerate(run))
        parts.append(
            f'<path class="spark-line" d="{path}" fill="none" stroke="#98a2b3" stroke-width="1.5" '
            f'stroke-linejoin="round" stroke-linecap="round"/>'
        )
    for i, (m, v) in enumerate(zip(months, values, strict=True)):
        text = f"{m:%B %Y}: " + (f"{v:g}{escape(unit)}" if v is not None else "nothing captured")
        parts.append(
            f'<rect class="hit" x="{px(i) - step / 2:.1f}" y="0" width="{step:.1f}" height="{height}" fill="#000" '
            f'fill-opacity="0"><title>{text}</title></rect>'
        )
    last = max(i for i, v in enumerate(values) if v is not None)
    parts.append(
        f'<circle class="spark-end" cx="{px(last):.1f}" cy="{py(values[last]):.1f}" r="2.5" fill="#2a78d6"/></svg>'
    )
    return "".join(parts)


# -- A figure's history, opened (graphs.py) -----------------------------------------------------------

LABEL = 'fill="#1d2330" font-size="12" font-weight="600" font-family="Source Sans 3, sans-serif"'
OUTER = 'fill="none" stroke="#7b8794" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"'
QUIET = 'fill="none" stroke-width="2" stroke-dasharray="2 5" stroke-linecap="round"'
# Drawn once for a laptop and once for a phone, where a shrunk chart can't be read, and in a PDF once for paper.
WIDE, NARROW, PAPER = (1100, 230), (340, 230), (680, 200)


@dataclass(frozen=True)
class Line:
    """One line of ``history()``: a value for each day, and what the last one is called at its end."""

    values: list[float]
    name: str
    outer: bool = False  # the whole the other line is part of, drawn in grey
    counts: str = ""  # what its values count, said after each one: "used", "compliant"


def _ticks(top: float, whole: bool, unit: float = 1) -> list[float]:
    """Three to six round values from zero up to ``top``."""
    rough = top / unit / 5
    if rough <= 0:
        return [0]
    power = 10.0
    while power > rough:
        power /= 10
    while power * 10 <= rough:
        power *= 10
    step = next(m * power for m in (1, 2, 5, 10) if m * power >= rough)
    step = (max(step, 1) if whole else step) * unit
    return [step * i for i in range(int(top / step + 1e-9) + 1)]


def _months(first: date, last: date) -> list[date]:
    """The first of each month between two days."""
    out, day = [], first.replace(day=1)
    while day <= last:
        if day >= first:
            out.append(day)
        day = (day.replace(day=28) + timedelta(days=4)).replace(day=1)
    return out


def history(
    days: list[date],
    lines: list[Line],
    *,
    label: str,
    show: Callable[[float], str],
    unit: float = 1,
    whole: bool = True,
    marks: list[int] | None = None,
    selected: int | None = None,
    band: str = "",
    size: tuple[int, int] = WIDE,
) -> str:
    """One figure over time, or two where one is part of the other (the outer first), from zero.

    With ``marks``, the days it moved, the line keeps its value until the next reading, each of those days has a dot,
    and the plot is cut into a strip for each (``data-step``) that a page opens. Without, it's drawn from point to
    point and every day has a strip (``data-day``), as ``line_chart``'s do. A stretch nothing was read in is dotted.
    ``band`` is what the space between two lines says, written in it where it fits.
    """
    if len(days) < 2 or not lines:
        return ""
    width, height = size
    named = len(lines) > 1
    pad_l, pad_t, pad_b = 48 if max(map(len, map(show, lines[0].values))) > 5 else 34, 14, 24
    pad_r = 14 + 7 * max(len(line.name) for line in lines) if named else 46 if whole else 14
    w, h = width - pad_l - pad_r, height - pad_t - pad_b
    x0, span = days[0].toordinal(), max(days[-1].toordinal() - days[0].toordinal(), 1)
    biggest = max(max(line.values) for line in lines)
    ticks = _ticks(biggest * 1.05 or 1, whole, unit)
    top = max(biggest * 1.05, ticks[-1], 1 if whole else 0) or 1

    def px(d: date) -> float:
        return pad_l + w * (d.toordinal() - x0) / span

    def py(v: float) -> float:
        return pad_t + h - h * v / top

    kind = "line steps" if marks is not None else "line"
    parts = [
        f'<svg class="chart history {kind}" viewBox="0 0 {width} {height}" role="img" aria-label="{escape(label)}" '
        'xmlns="http://www.w3.org/2000/svg">'
    ]
    for v in ticks:
        parts.append(f'<line class="grid" x1="{pad_l}" x2="{pad_l + w}" y1="{py(v):.1f}" y2="{py(v):.1f}" {GRID}/>')
        parts.append(
            f'<text class="axis" x="{pad_l - 8}" y="{py(v) + 4:.1f}" text-anchor="end" {AXIS}>{escape(show(v))}</text>'
        )
    shown = [d for d in _months(days[0], days[-1]) if px(d) <= pad_l + w - 12]
    every = max(1, -(-len(shown) * 44 // w))  # room for each month's name
    for d in shown[::every]:
        name = f"{d:%b %Y}" if d.month == 1 else f"{d:%b}"
        parts.append(f'<text class="axis" x="{px(d):.1f}" y="{height - 6}" text-anchor="middle" {AXIS}>{name}</text>')
    if not shown:  # under a month: its first and last day
        for d, anchor in ((days[0], "start"), (days[-1], "end")):
            parts.append(
                f'<text class="axis" x="{px(d):.1f}" y="{height - 6}" text-anchor="{anchor}" {AXIS}>'
                f"{d.day} {d:%b}</text>"
            )
    gaps = [(b - a).days for a, b in pairwise(days)]
    long = max(2, 2 * sorted(gaps)[len(gaps) // 2])

    def path(values: list[float], runs: bool | None = None) -> str:
        """The line through ``values``; with ``runs``, only its stretches that were read (True) or weren't (False)."""
        out = [f"M{px(days[0]):.1f},{py(values[0]):.1f}"]
        for i, gap in enumerate(gaps, 1):
            x, y, back = px(days[i]), py(values[i]), py(values[i - 1])
            if runs is None or runs == (gap <= long):
                out.append(f"L{x:.1f},{back:.1f} L{x:.1f},{y:.1f}" if marks is not None else f"L{x:.1f},{y:.1f}")
            else:
                out.append(f"M{x:.1f},{y:.1f}")
        return " ".join(out)

    inner = lines[-1]
    if named and all(a >= b for a, b in zip(lines[0].values, inner.values, strict=True)):
        # Round the space: out along the outer line, back along the inner one.
        there, back = path(lines[0].values), []
        for i in range(len(days) - 1, -1, -1):
            x, y = px(days[i]), py(inner.values[i])
            back.append(f"L{x:.1f},{y:.1f}")
            if i and marks is not None:
                back.append(f"L{x:.1f},{py(inner.values[i - 1]):.1f}")
        parts.append(f'<path class="between" d="{there} {" ".join(back)} Z" fill="#2a78d6" fill-opacity="0.1"/>')
    elif not named:
        base = py(0)
        parts.append(
            f'<path class="area" d="{path(inner.values)} L{px(days[-1]):.1f},{base:.1f} L{pad_l},{base:.1f} Z" '
            f'fill="#2a78d6" fill-opacity="0.08" stroke="none"/>'
        )
    for line in lines:
        cls, style = ("outer", OUTER) if line.outer else ("series", SERIES)
        parts.append(f'<path class="{cls}" d="{path(line.values, True)}" {style}/>')
        if any(g > long for g in gaps):
            colour = "#7b8794" if line.outer else "#2a78d6"
            parts.append(f'<path class="{cls} unread" d="{path(line.values, False)}" stroke="{colour}" {QUIET}/>')
    if band and named:
        # In the middle of the space, if there's room there for the words.
        room = [py(b) - py(a) for a, b in zip(lines[0].values, inner.values, strict=True)]
        half = 3.2 * len(band)
        if 2 * half < w:
            mid = pad_l + w / 2
            begins = max(i for i in range(len(days)) if px(days[i]) <= mid - half)
            under = [begins, *(i for i in range(begins + 1, len(days)) if px(days[i]) <= mid + half)]
            if min(room[i] for i in under) >= 22:
                high = max(py(lines[0].values[i]) for i in under)
                low = min(py(inner.values[i]) for i in under)
                if low - high >= 20:
                    parts.append(
                        f'<text class="name" x="{mid:.1f}" y="{(low + high) / 2 + 4:.1f}" text-anchor="middle" '
                        f"{LABEL}>{escape(band)}</text>"
                    )
    if marks is not None and selected is not None:
        x = px(days[selected])
        parts.append(
            f'<line class="chosen-line" x1="{x:.1f}" x2="{x:.1f}" y1="{pad_t}" y2="{pad_t + h}" stroke="#5d6676" '
            f'stroke-width="1" stroke-dasharray="3 3"/>'
        )
    end = px(days[-1])
    if named:  # each line named at its end, kept apart when they meet
        ys = [py(line.values[-1]) for line in lines]
        if abs(ys[0] - ys[1]) < 15:
            centre = min(max(sum(ys) / 2, pad_t + 8), pad_t + h - 8)
            ys = [centre - 8, centre + 8] if ys[0] <= ys[1] else [centre + 8, centre - 8]
        for line, y in zip(lines, ys, strict=True):
            fill = "#7b8794" if line.outer else "#2a78d6"
            parts.append(
                f'<circle class="{"outer-end" if line.outer else "end"}" cx="{end:.1f}" '
                f'cy="{py(line.values[-1]):.1f}" r="4" fill="{fill}" stroke="#ffffff" stroke-width="2"/>'
                f'<text class="name" x="{end + 9:.1f}" y="{y + 4:.1f}" {LABEL}>{escape(line.name)}</text>'
            )
    else:
        parts.append(f'<circle class="end" cx="{end:.1f}" cy="{py(inner.values[-1]):.1f}" r="4" {END}/>')
        if whole:
            parts.append(
                f'<text class="name" x="{end + 10:.1f}" y="{py(inner.values[-1]) + 4:.1f}" {LABEL}>'
                f"{escape(inner.name)}</text>"
            )
    small = marks is not None and len(marks) > w / 24  # more than there's room to pick apart
    for i in marks or ():
        on = i == selected
        r = 6 if on else 2.5 if small else 4.5
        parts.append(
            f'<circle class="mark{" chosen" if on else ""}" cx="{px(days[i]):.1f}" cy="{py(inner.values[i]):.1f}" '
            f'r="{r}" fill="{"#2a78d6" if on else "#ffffff"}" stroke="#2a78d6" stroke-width="2"/>'
        )
    # A strip for each day that can be opened, each as wide as the ground nearest to it.
    spots = marks if marks is not None else list(range(len(days)))
    at = [px(days[i]) for i in spots]
    mids = [(a + b) / 2 for a, b in pairwise(at)]
    for i, x, left, right in zip(spots, at, [pad_l, *mids], [*mids, pad_l + w + 6], strict=False):
        said = ", ".join(f"{show(line.values[i])} {line.counts}".rstrip() for line in lines)
        what = "step" if marks is not None else "day"
        text = f"{days[i].day} {days[i]:%b %Y}: {said}"
        parts.append(
            f'<rect class="hit" x="{left:.2f}" y="{pad_t}" width="{right - left:.2f}" height="{h}" fill="#000" '
            f'fill-opacity="0" data-{what}="{days[i].isoformat()}" data-at="{x:.2f},{py(inner.values[i]):.1f}" '
            f'data-value="{escape(said)}"><title>{escape(text)}</title></rect>'
        )
    parts.append("</svg>")
    return "".join(parts)


WIDE_DAYS, NARROW_DAYS = (1100, 210), (340, 210)


def event_days(
    days: list[tuple[date, int, int, bool, bool, str]],
    *,
    label: str,
    tone: str = "bad",
    selected: date | None = None,
    size: tuple[int, int] = WIDE_DAYS,
) -> str:
    """A column a day, in one or two kinds, oldest first: ``(day, first kind, second, whether it was read, whether to
    mark it, hover text)``. A day that wasn't read has a faint track and can't be opened (``data-step``); a marked one
    has a triangle over it. ``tone`` is the second kind's: "bad" for failures, "2" for another kind of thing. The page
    prints the legend."""
    if not days:
        return ""
    width, height = size
    pad_l, pad_r, pad_t, pad_b = 40, 4, 18, 24
    w, h = width - pad_l - pad_r, height - pad_t - pad_b
    biggest = max((a + b for _, a, b, *_ in days), default=0)
    ticks = _ticks(biggest or 1, True)
    top = max(biggest, ticks[-1], 1)
    slot = w / len(days)
    bar = max(min(slot * 0.62, 26), 2)

    def py(v: float) -> float:
        return pad_t + h - h * v / top

    parts = [
        f'<svg class="chart history days" viewBox="0 0 {width} {height}" role="img" aria-label="{escape(label)}" '
        'xmlns="http://www.w3.org/2000/svg">'
    ]
    for v in ticks:
        parts.append(f'<line class="grid" x1="{pad_l}" x2="{pad_l + w}" y1="{py(v):.1f}" y2="{py(v):.1f}" {GRID}/>')
        parts.append(f'<text class="axis" x="{pad_l - 8}" y="{py(v) + 4:.1f}" text-anchor="end" {AXIS}>{v:,.0f}</text>')
    every = max(1, -(-52 * len(days) // w))  # room for each date
    second = ("tone-2", "#eb6834") if tone == "2" else ("bad", STATUS_FILL["critical"])
    for i, (d, first, other, read, mark, text) in enumerate(days):
        left, x = pad_l + slot * i, pad_l + slot * i + (slot - bar) / 2
        if (len(days) - 1 - i) % every == 0:
            parts.append(
                f'<text class="axis" x="{left + slot / 2:.1f}" y="{height - 6}" text-anchor="middle" {AXIS}>'
                f"{d.day} {d:%b}</text>"
            )
        if d == selected:
            parts.append(
                f'<rect class="chosen-day" x="{left:.1f}" y="{pad_t - 16}" width="{slot:.1f}" height="{h + 16}" '
                'rx="3" fill="#e8ebf0"/>'
            )
        y = py(0)
        if not read:
            parts.append(
                f'<rect class="nodata" x="{x:.1f}" y="{y - 3:.1f}" width="{bar:.1f}" height="3" fill="{TRACK}"/>'
            )
        for value, (cls, fill) in ((first, ("good", "#2a78d6")), (other, second)):
            if read and value:
                tall = max(h * value / top - (2 if cls != "good" and first else 0), 2)
                y -= tall + (2 if cls != "good" and first else 0)
                parts.append(
                    f'<rect class="{cls}" x="{x:.1f}" y="{y:.1f}" width="{bar:.1f}" height="{tall:.1f}" '
                    f'rx="{min(1.5, bar / 4):.1f}" fill="{fill}"/>'
                )
        if mark and read:
            mid, tip = left + slot / 2, y - 4
            parts.append(f'<path class="flag" d="M{mid - 5:.1f},{tip - 8:.1f} h10 l-5,8 Z" fill="#1d2330"/>')
        opens = f' data-step="{d.isoformat()}"' if read else ""
        parts.append(
            f'<rect class="hit" x="{left:.1f}" y="{pad_t - 16}" width="{slot:.1f}" height="{h + 16}" fill="#000" '
            f'fill-opacity="0"{opens}><title>{escape(text)}</title></rect>'
        )
    parts.append("</svg>")
    return "".join(parts)


_DAY = re.compile(
    r'<rect class="hit[^"]*"[^>]*data-day="(\d{4}-\d\d-\d\d)"[^>]*data-at="([\d.]+),([\d.]+)"[^>]*><title>[^<]*'
)


def mark_days(svg: str, said: dict[str, str]) -> tuple[str, list[str]]:
    """A ``line_chart`` with a triangle over each day in ``said`` that's on it, whose words are added to what the day
    says; and the days that were marked."""
    marks, found = [], []

    def one(m: re.Match) -> str:
        if m[1] not in said:
            return m[0]
        x, y = float(m[2]), max(float(m[3]) - 7, 9)
        marks.append(f'<path class="flag" d="M{x - 5:.1f},{y - 8:.1f} h10 l-5,8 Z" fill="#1d2330"/>')
        found.append(m[1])
        return f"{m[0]}; {escape(said[m[1]])}"

    svg = _DAY.sub(one, svg)
    head, _, rest = svg.partition('<rect class="hit')  # under the strips, so each day can still be picked
    return (f'{head}{"".join(marks)}<rect class="hit{rest}' if marks else svg), found
