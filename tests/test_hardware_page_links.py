"""Every relative link on the board pages under docs/hardware/ reaches a file git tracks in this repository, and a
link to a heading of a Markdown page reaches a heading that page has.

The pages name where a fact is kept ("the pin order is in docs/wiring/acorn/", "the detach rule is in ..."). When that
place moved, the pages went on pointing at it (test-designs issue 455: acorn.md sent readers to acorn-pinmap.md for
four things it no longer held). A link that no longer resolves fails here.
"""

import functools
import pathlib
import re
import subprocess

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
PAGES = sorted((REPO / "docs/hardware").glob("*.md"))
LINK = re.compile(r"\]\(([^)\s]+)\)")
# Links known not to resolve, each until the change named beside it removes it. The last test fails when one
# resolves again, so the list cannot outlive its entries.
KNOWN = {
    # build output, which is not in the repository: the Tiny Tapeout page's fix (test-designs issue 455)
    "tt-fpga.md": {
        "../../designs/uart/build/tt-fpga-yosys-nextpnr/gateware/",
        "../../designs/pmod-loopback/build/tt-fpga-yosys-nextpnr/gateware/",
        "../../designs/pmod-pin-id/build/tt-fpga-yosys-nextpnr/gateware/",
    },
}


def anchors(page):
    """The anchors GitHub gives a page's headings: lower case, punctuation dropped, spaces to hyphens."""
    out, fence = set(), False
    for line in page.read_text().split("\n"):
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        elif not fence and (m := re.match(r"^#{1,6} (.+?)\s*#*$", line)):
            out.add(re.sub(r"[^\w\- ]", "", m[1].strip().lower()).replace(" ", "-"))
    return out


def links(page):
    text, fence, out = page.read_text(), False, []
    for line in text.split("\n"):
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        elif not fence:
            out += [t for t in LINK.findall(line) if not re.match(r"^[a-z]+:", t)]
    return out


@functools.cache
def tracked():
    """The repository's files as git tracks them, and every directory that holds one: a link reaches what a clean
    checkout has, not build output or anything else lying in this one."""
    files = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, check=True).stdout
    paths = {pathlib.PurePosixPath(f) for f in files.decode().split("\0") if f}
    return paths | {d for f in paths for d in f.parents}


def broken(page):
    bad = {}
    for target in links(page):
        path, _, anchor = target.partition("#")
        dest = (page.parent / path).resolve() if path else page
        rel = dest.relative_to(REPO) if dest.is_relative_to(REPO) else None
        if rel is None or pathlib.PurePosixPath(rel.as_posix()) not in tracked():
            bad[target] = "no such file in the repository"
        elif anchor and dest.suffix == ".md" and anchor not in anchors(dest):
            bad[target] = f"no heading #{anchor}"
    return bad


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_every_relative_link_resolves(page):
    bad = {t: why for t, why in broken(page).items() if t not in KNOWN.get(page.name, set())}
    assert not bad, f"{page.relative_to(REPO)}: " + "; ".join(f"{t}: {why}" for t, why in bad.items())


def test_every_known_broken_link_is_still_broken():
    for name, targets in KNOWN.items():
        assert targets <= set(broken(REPO / "docs/hardware" / name)), f"{name}: remove the fixed links from KNOWN"
