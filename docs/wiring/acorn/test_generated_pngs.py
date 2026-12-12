# SPDX-License-Identifier: Apache-2.0
"""gen.py --check holds each committed PNG to the file render.py wrote (stale_pngs, #318).

Run: uv run --no-project --with pytest --with pillow --with fonttools pytest docs/wiring/acorn/test_generated_pngs.py
"""

import hashlib

import gen
import pytest

FILES = {"a.svg": "<svg>a</svg>", "b.svg": "<svg>b</svg>", "pins.md": "a table"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def out(tmp_path):
    """generated/ as render.py leaves it."""
    lines = []
    for name in ("a", "b"):
        (tmp_path / f"{name}.png").write_bytes(b"png of " + name.encode())
        lines.append(f"{sha(FILES[f'{name}.svg'].encode())}  {name}.svg")
        lines.append(f"{sha((tmp_path / f'{name}.png').read_bytes())}  {name}.png")
    (tmp_path / "png-sources.sha256").write_text("\n".join(lines) + "\n")
    return tmp_path


def test_the_pngs_render_py_wrote_pass(out):
    assert gen.stale_pngs(FILES, out) == []


def test_a_png_changed_by_hand_is_named(out):
    (out / "a.png").write_bytes(b"another picture")
    assert gen.stale_pngs(FILES, out) == ["a.png (not the file render.py wrote; run render.py)"]


def test_a_png_older_than_its_svg_is_named(out):
    bad = gen.stale_pngs({**FILES, "b.svg": "<svg>new</svg>"}, out)
    assert bad == ["b.png (rendered from an older b.svg; run render.py)"]


def test_a_png_whose_own_hash_was_never_recorded_is_named(out):
    listed = out / "png-sources.sha256"
    listed.write_text("".join(x for x in listed.read_text().splitlines(keepends=True) if "a.png" not in x))
    assert gen.stale_pngs(FILES, out) == ["a.png (not the file render.py wrote; run render.py)"]


def test_a_missing_png_is_named(out):
    (out / "b.png").unlink()
    assert gen.stale_pngs(FILES, out) == ["b.png (missing; run render.py)"]


def test_a_png_of_no_drawing_is_named(out):
    (out / "old.png").write_bytes(b"left behind")
    assert gen.stale_pngs(FILES, out) == ["old.png (no drawing of that name)"]


def test_without_the_list_every_png_is_named(out):
    (out / "png-sources.sha256").unlink()
    assert len(gen.stale_pngs(FILES, out)) == 2


def test_a_listed_name_that_is_no_drawing_is_named(out):
    with (out / "png-sources.sha256").open("a") as f:
        f.write(f"{sha(b'gone')}  gone.svg\n")
    assert gen.stale_pngs(FILES, out) == ["png-sources.sha256 (lists gone.svg, which is no drawing; run render.py)"]


def test_gen_py_check_fails_on_a_changed_png(out, monkeypatch):
    """The command CI runs, with the drawings stubbed (drawing them all takes a minute)."""
    for name, text in FILES.items():
        (out / name).write_text(text)
    monkeypatch.setattr(gen, "build", lambda search: FILES)
    monkeypatch.setattr(gen, "OUT", out)
    gen.main(["--check"])
    (out / "a.png").write_bytes(b"another picture")
    with pytest.raises(SystemExit, match=r"a\.png \(not the file render\.py wrote"):
        gen.main(["--check"])
