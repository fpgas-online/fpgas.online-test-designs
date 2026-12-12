# SPDX-License-Identifier: Apache-2.0
"""gen.py --check, for every board's sheets, holds each committed PNG to the file render.py wrote (stale_pngs, #318).

Run: uv run --no-project --with pytest --with pillow --with fonttools pytest docs/diagrams/test_generated_pngs.py
"""

import hashlib
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))  # docs, for diagrams

from diagrams import generated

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
    assert generated.stale_pngs(FILES, out) == []


def test_a_png_changed_by_hand_is_named(out):
    (out / "a.png").write_bytes(b"another picture")
    assert generated.stale_pngs(FILES, out) == ["a.png (not the file render.py wrote; run render.py)"]


def test_a_png_older_than_its_svg_is_named(out):
    bad = generated.stale_pngs({**FILES, "b.svg": "<svg>new</svg>"}, out)
    assert bad == ["b.png (rendered from an older b.svg; run render.py)"]


def test_a_png_whose_own_hash_was_never_recorded_is_named(out):
    listed = out / "png-sources.sha256"
    listed.write_text("".join(x for x in listed.read_text().splitlines(keepends=True) if "a.png" not in x))
    assert generated.stale_pngs(FILES, out) == ["a.png (not the file render.py wrote; run render.py)"]


def test_a_missing_png_is_named(out):
    (out / "b.png").unlink()
    assert generated.stale_pngs(FILES, out) == ["b.png (missing; run render.py)"]


def test_without_the_list_every_png_is_named(out):
    (out / "png-sources.sha256").unlink()
    assert len(generated.stale_pngs(FILES, out)) == 2


def test_a_listed_name_that_is_no_drawing_is_named(out):
    with (out / "png-sources.sha256").open("a") as f:
        f.write(f"{sha(b'gone')}  gone.svg\n")
    assert generated.stale_pngs(FILES, out) == [
        "png-sources.sha256 (lists gone.svg, which is no drawing; run render.py)"
    ]


def test_the_check_ci_runs_fails_on_a_changed_png_and_on_one_of_no_drawing(out):
    for name, text in FILES.items():
        (out / name).write_text(text)
    generated.check(FILES, out)
    (out / "a.png").write_bytes(b"another picture")
    (out / "old.png").write_bytes(b"left behind")
    with pytest.raises(SystemExit) as stopped:
        generated.check(FILES, out)
    assert "a.png (not the file render.py wrote; run render.py)" in str(stopped.value)
    assert "old.png (the generator no longer writes it)" in str(stopped.value)
