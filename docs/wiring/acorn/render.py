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

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

from diagrams import chrome

chrome.render_directory(pathlib.Path(__file__).parent.resolve() / "generated")
