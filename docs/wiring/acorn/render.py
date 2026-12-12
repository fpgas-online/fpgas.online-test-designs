# /// script
# requires-python = ">=3.11"
# dependencies = ["pillow==12.3.0"]
# ///
# SPDX-License-Identifier: Apache-2.0
"""Render generated/*.svg to PNG with headless Chrome, at 2x, for pages and PDFs that cannot use the SVG.

Run:  uv run render.py
Each SVG is rendered at its own size, read from its root element (docs/diagrams/chrome.py). Google Chrome is
used where it is installed, Chromium otherwise.
"""

import hashlib
import pathlib
import shutil
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

from diagrams import chrome

out = pathlib.Path(__file__).parent.resolve() / "generated"
chrome.browser()  # stops here, with its message, if there is no browser
profile = chrome.new_profile(out.parent)  # Chrome's own files: removed below
sources = []
try:
    for svg in sorted(out.glob("*.svg")):
        png = svg.with_suffix(".png")
        width, height = chrome.render_svg(svg, png, profile)
        sources += [f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in (svg, png)]
        print(png.name, f"{width} x {height}", png.stat().st_size)
finally:
    shutil.rmtree(profile)
# Each PNG and the SVG it was rendered from: `gen.py --check` fails if a PNG is older than its SVG, or is not the
# file this render wrote.
(out / "png-sources.sha256").write_text("".join(sources))
