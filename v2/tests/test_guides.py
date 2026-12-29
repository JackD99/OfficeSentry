"""The guides name pages, settings and commands that exist, and every link in them and to them goes somewhere."""

from __future__ import annotations

import html
import re
from pathlib import Path

import pytest

from officesentry.reports import registry
from officesentry.web import places
from officesentry.web.settings_pages import ELSEWHERE, MINE, SETTINGS, SUBJECTS

ROOT = Path(__file__).resolve().parents[2]
V2 = ROOT / "v2"
pytestmark = pytest.mark.skipif(not (ROOT / "website").is_dir(), reason="only the whole repository has every guide")

HISTORY = {"CHANGELOG.md", "CLAUDE.md"}  # what was true then, and notes for whoever changes the code
FENCE = re.compile(r"^( *)```.*?^\1```", re.M | re.S)
CODE = re.compile(r"`[^`\n]*`")
LINK = re.compile(r"\]\(([^()\s]+(?:\([^()\s]*\))?)\)|(?:href|src)=\"([^\"]+)\"")


def _guides() -> list[Path]:
    found = [*ROOT.glob("*.md"), *V2.glob("*.md"), *(V2 / "docs").rglob("*.md"), ROOT / "examples" / "README.md"]
    return sorted(p for p in found if p.name not in HISTORY)


def _name(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


GUIDES = {_name(p): p.read_text(encoding="utf-8") for p in _guides()} if (ROOT / "website").is_dir() else {}


def _slug(heading: str) -> str:
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def _anchors(text: str) -> set[str]:
    """The headings' addresses, as GitHub and the website make them."""
    found: dict[str, int] = {}
    out = set(re.findall(r'(?:id|name)="([^"]+)"', text))
    for heading in re.findall(r"^#{1,6} +(.+?) *$", FENCE.sub("", text), re.M):
        words = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading)
        slug = _slug(words)
        n = found[slug] = found.get(slug, -1) + 1
        out.add(f"{slug}-{n}" if n else slug)
    return out


def test_no_two_sections_of_a_guide_have_the_same_name():
    """A link to the second one would break as soon as the first is taken out."""
    joined = {"ticketing", "standards-and-checks", "seats-and-renewals", "reading-microsoft-365", "evidence"}
    for name in joined:
        titles = re.findall(r"^#{1,6} +(.+?) *$", FENCE.sub("", GUIDES[f"v2/docs/{name}.md"]), re.M)
        assert len(titles) == len(set(titles)), name


def test_every_link_in_a_guide_goes_somewhere():
    dead = []
    for name, text in GUIDES.items():
        for match in LINK.finditer(CODE.sub("", FENCE.sub("", text))):
            target = match[1] or match[2]
            if re.match(r"[a-z]+:", target):
                continue
            path, _, anchor = target.partition("#")
            to = (ROOT / name).parent.joinpath(path).resolve() if path else ROOT / name
            if not to.exists():
                dead.append(f"{name}: {target}")
            elif anchor and to.suffix == ".md" and anchor not in _anchors(to.read_text(encoding="utf-8")):
                dead.append(f"{name}: {target} has no such heading")
    assert not dead, "\n".join(dead)


def test_old_releases_notes_still_open_a_guide():
    """What the changelog links to keeps its file when it's joined to another: its first line says where it went."""
    for target in set(re.findall(r"\]\((v2/[^)#\s]+)", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))):
        assert (ROOT / target).exists(), target
    for name, text in GUIDES.items():
        if m := re.match(r"<!-- moved: (\S+) -->", text):
            assert f"]({m[1]})" in text, name


def test_the_way_in_names_every_guide():
    way_in = GUIDES["v2/README.md"]
    guides = [n for n, t in GUIDES.items() if re.match(r"v2/docs/[^/]+$", n) and not t.startswith("<!-- moved: ")]
    left_out = {"v2/docs/assurance-case.md"}  # for whoever judges the project's security: SECURITY.md links to it
    assert not [n for n in guides if f"({n.removeprefix('v2/')}" not in way_in and n not in left_out]
    assert len(way_in.split()) < 1200, "it's meant to be read in five minutes"


def test_no_guide_links_to_one_that_has_moved():
    moved = {n for n, t in GUIDES.items() if t.startswith("<!-- moved: ")}
    assert "v2/docs/autotask.md" in moved
    late = []
    for name, text in GUIDES.items():
        for match in LINK.finditer(text):
            path = (match[1] or match[2]).partition("#")[0]
            if path and not re.match(r"[a-z]+:", path):
                to = (ROOT / name).parent.joinpath(path).resolve()
                if to.is_relative_to(ROOT) and to.relative_to(ROOT).as_posix() in moved:
                    late.append(f"{name}: {path}")
    assert not late, "\n".join(late)


# -- The names in the app ---


def _app_text() -> str:
    """Every word the app can show, folded so that a name is found however it's written."""
    files = [p for p in (V2 / "officesentry").rglob("*") if p.suffix in {".py", ".html", ".js", ".json"}]
    text = "\n".join(p.read_text(encoding="utf-8") for p in files if "geo" not in p.parts)
    return _fold(re.sub(r"<[^>]+>", "", text))


def _fold(text: str) -> str:
    text = html.unescape(text).replace("’", "'").replace("\\'", "'").replace("\\u2019", "'")
    return re.sub(r"[\s\"']+", " ", text).casefold()


@pytest.fixture(scope="module")
def app_text() -> str:
    return _app_text()


# Where a path starts, when it's one of ours: not Microsoft's, GitHub's or another product's.
OURS = ("Settings", "Planning", "Today", "Clients", "Reports", "My account", "Reviews", "Views", "Columns")
# A path is in italics or bold, or is what a link says, with its steps between arrows.
PATH = re.compile(r"(?<![*\w])(\*{1,2})([^*\n]+(?:\n[^*\n]+)?)\1(?![*\w])")


def _paths() -> list[tuple[str, list[str]]]:
    found = []
    for name, text in GUIDES.items():
        for match in PATH.finditer(
            re.sub(r"^.*(?:GitHub|repository).*$", "", CODE.sub("", FENCE.sub("", text)), flags=re.M)
        ):
            steps = [" ".join(s.split()) for s in re.split(r"→|›", match[2])]
            if len(steps) > 1 and steps[0] in OURS:
                found.append((name, [s.strip(" .,:") for s in steps]))
    return found


def _settings_names() -> set[str]:
    """Every settings page and subject for all clients, and a client's own (``tenant_header`` in _macros.html)."""
    ours = {p.title for p in (*SETTINGS, *MINE, *ELSEWHERE, *SUBJECTS) if p.title}
    macros = (V2 / "officesentry/web/templates/_macros.html").read_text(encoding="utf-8")
    subjects = re.search(r"{% set CLIENT_SETTINGS = \((.*?)\) %}", macros, re.S)[1]
    return (
        ours
        | set(re.findall(r"\('([A-Z][^']+)', \(", subjects))
        | set(re.findall(r"\('\w+', '([^']+)', url_for", macros))
    )


def test_every_setting_a_guide_names_is_there():
    names = {_fold(n).strip() for n in _settings_names()}
    paths = [(guide, steps) for guide, steps in _paths() if steps[0] == "Settings"]
    assert len(paths) > 100
    gone = {f"{guide}: {' → '.join(steps)}" for guide, steps in paths if _fold(steps[1]).strip() not in names}
    assert not gone, "\n".join(sorted(gone))


def test_every_page_and_button_on_the_way_there_is_in_the_app(app_text):
    menu = {_fold(v.link).strip() for p in places.PLACES for v in p.views}
    gone = set()
    for guide, steps in _paths():
        for step in steps[1:]:
            said = _fold(step).strip()
            if said not in app_text and said not in menu:
                gone.add(f"{guide}: {' → '.join(steps)}: {step}")
    assert not gone, "\n".join(sorted(gone))


def test_every_report_in_the_list_of_reports_is_one():
    """report-list.md starts each report with its name, in italics."""
    names = {_fold(r.title).strip() for r in registry.DECLARED.values()}
    listed = re.findall(r"^- \*([^*]+)\*", GUIDES["v2/docs/report-list.md"], re.M)
    assert len(listed) > 60
    listed = [_fold(n).strip().removesuffix(", in the detailed reports") for n in listed]
    assert not [n for n in listed if n not in names]


# -- Commands, settings on the server and links from the app ---


def test_every_server_setting_a_guide_names_is_read():
    source = "\n".join(
        p.read_text(encoding="utf-8", errors="ignore")
        for p in [*V2.rglob("*.py"), *V2.glob("*.y*ml"), *V2.glob(".env*"), *(V2 / "deploy").rglob("*")]
        if p.is_file() and "tests" not in p.parts
    )
    named = {(n, v) for n, t in GUIDES.items() for v in re.findall(r"\bOFFICESENTRY_[A-Z0-9_]+[A-Z0-9]\b", t)}
    assert len(named) > 20
    named = {(n, v) for n, v in named if v not in {"OFFICESENTRY_TOKEN", "OFFICESENTRY_URL"}}  # in example scripts
    known = {m[1] for m in re.finditer(r'_env\w*\(\s*"([A-Z0-9_]+)"', source)}
    assert not {f"{n}: {v}" for n, v in named if v not in source and v.removeprefix("OFFICESENTRY_") not in known}


def test_every_command_a_guide_gives_is_one():
    main = (V2 / "officesentry/__main__.py").read_text(encoding="utf-8")
    commands = set(re.findall(r"add_parser\(\s*['\"]([\w-]+)", main))
    named = {
        (n, c)
        for n, t in GUIDES.items()
        for c in re.findall(r"-m\s+officesentry\s+([a-z][\w-]+)", t.replace("\\\n", " "))
    }
    assert len(named) > 10
    assert not {f"{n}: {c}" for n, c in named if c not in commands}


def test_every_link_from_the_app_opens_a_guide():
    """To the website's guides, to a guide on GitHub, or to a heading in DEPLOY.md that a message names."""
    slugs = dict(
        re.findall(r"Doc\(\s*\"([^\"]+)\",\s*\"([^\"]+)\"", (ROOT / "website/build.py").read_text(encoding="utf-8"))
    )
    pages = {slug: path for path, slug in slugs.items()}
    dead = []
    for path in [
        *(V2 / "officesentry").rglob("*.py"),
        *(V2 / "officesentry").rglob("*.html"),
        *(V2 / "deploy").rglob("*"),
    ]:
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for slug, anchor in re.findall(r"officesentry\.co\.uk/docs/([\w/-]+?)/?(?:#([\w-]+))?(?=[\"'\s)<])", text):
            if slug not in pages:
                dead.append(f"{_name(path)}: /docs/{slug}/")
            elif anchor and anchor not in _anchors((ROOT / pages[slug]).read_text(encoding="utf-8")):
                dead.append(f"{_name(path)}: /docs/{slug}/#{anchor}")
        for file in re.findall(
            r"(?<![\w/])(?:https://github\.com/JackD99/OfficeSentry/blob/main/)?((?:v2/)?docs/[\w/-]+\.md)", text
        ):
            if not (ROOT / file).exists() and not (V2 / file).exists():
                dead.append(f"{_name(path)}: {file}")
        joined = re.sub(r"[\"']\s*\n\s*f?[\"']", "", text)
        for quoted in re.findall(r"DEPLOY\.md, \\?[\"“]([^\"”\\]+)\\?[\"”]", joined):
            if _slug(" ".join(quoted.split())) not in _anchors(GUIDES["v2/DEPLOY.md"]):
                dead.append(f"{_name(path)}: DEPLOY.md, {quoted}")
    assert not dead, "\n".join(dead)
