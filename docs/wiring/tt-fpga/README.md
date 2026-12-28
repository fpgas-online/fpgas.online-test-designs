# Tiny Tapeout FPGA demo board wiring

How a Tiny Tapeout demo board that carries the FPGA breakout (a Lattice iCE40UP5K) is wired to its host, a
Raspberry Pi with a Digilent Pmod HAT: kept as one table and turned into everything that shows it. Modelled on
the [Acorn generator](../acorn/README.md), and built from the same pieces ([`docs/diagrams/`](../../diagrams/)).

| File | What it is |
|---|---|
| `wiring.toml` | **The wiring.** Which iCE40 pin is which Tiny Tapeout signal, which demo board header and pin carries it, which Pmod HAT port each header is cabled to, which Raspberry Pi GPIO each port pin is; the serial port, the display, the pins that load the FPGA, the clock, the reset, the LED; what has been measured, with its date and place; and where every other fact comes from (`[sources]`). |
| `wiring.py` | Loads `wiring.toml` and refuses it if an iCE40 pin or a microcontroller pin is given twice, a group has not eight pins, a header has no cable or two headers share a port, an FPGA output lands on a Raspberry Pi GPIO that another wire shares, or a measurement has no date, place or record. Works out each wire's whole way, and which wires share a GPIO, so neither is written down twice. |
| `picture.py` | The cable picture, `tt-fpga-pmod-cables.svg`: both boards as a diagram, each cable, pin 1 marked. Also drawn with only some headers picked out (`-ui-uo`, `-uo`), for the page that is about those. And `tt-fpga-display.svg`: the seven-segment display, each segment lettered with the `uo_out` bit that lights it. Every picture is written twice, `<name>.svg` on light paper and `<name>-dark.svg` for the dark theme of docs.fpgas.online, its colours the roles of the shared [`docs/diagrams/palette.py`](../../diagrams/palette.py) (each group's colour in `wiring.toml` is a wire colour there, with its dark counterpart). Pin 1 is the same gold on both and the warning box keeps its gold edge. The build fails on any text of a dark picture short of 7:1 on the paper or 4.5:1 on a board, pad, tag or box; `gen.py` prints the light pictures' text under 4.5:1 as a report. |
| `tables.py` | The pages, as Markdown: `tt-fpga-cables.md` (which header to which port), `tt-fpga-pins-ui-uo.md`, `tt-fpga-pins-uio-uart.md`, `tt-fpga-pins-other.md` (wire by wire) and `tt-fpga-sources.md`. Each is complete in itself and repeats the picture and the sentences needed to find its header; headings start at level 3, to be included under a page's own section. Each picture is the pair `[![alt](x.png)](x.svg){.only-light}` and `[![alt](x-dark.png)](x-dark.svg){.only-dark}` (`docs/diagrams/generated.py`): the docs theme shows the one for its theme. |
| `gen.py` | Writes `generated/` from the table; `--check` fails if `generated/` is not what `wiring.toml` produces, or a PNG was rendered from an older SVG. |
| `render.py` | Renders every SVG in `generated/` (light and dark) to PNG with headless Chrome (or Chromium), for pages and PDFs that cannot take the SVG. |
| `generated/` | The output, committed. Do not edit it by hand. |
| `test_code_agrees.py` | **What stops the documentation and the tests drifting apart.** See below. |
| `test_wiring.py`, `test_tables.py`, `test_picture.py`, `test_output.py` | The checks on the table, the pages, the picture and its dark twin, and `--check` agreeing with what `gen.py` writes and removes. |

## The test code keeps its own numbers, and a test holds them to this table

The boot check judges a board's cabling against a table in
[`designs/pmod-pin-id/host/identify_pmod_pins.py`](../../../designs/pmod-pin-id/host/identify_pmod_pins.py)
(`BOARDS["tt"]`). That script, the loopback test and the serial bridge are installed on the Raspberry Pi
one file at a time, and the gateware's pins are in LiteX's own format
([`designs/_shared/tt_fpga_platform.py`](../../../designs/_shared/tt_fpga_platform.py)), so none of them can
read `wiring.toml`. `test_code_agrees.py` reads each of them and fails when any entry differs from
`wiring.toml`: every wire of the pin identification table, the Pmod HAT's GPIO lists, the wires the pin
identification design gives turns to, the loopback test's GPIO lists, every pin of the platform file, the
clock's pin and frequency in the serial bridge and the gateware, the serial bridge's pins, the FPGA device, and
where the display design puts the middle bar and the dot. A change to the wiring is made in `wiring.toml` and
in the code in the same commit, or the `Wiring sheets` workflow fails.

The loader, our openFPGALoader, is in another repository. Its microcontroller pins are held to what
[`docs/hardware/tt-fpga.md`](../../hardware/tt-fpga.md#programming) says about it; that page is checked against
the loader's source by hand.

## Changing the wiring

```console
$ uv run docs/wiring/tt-fpga/gen.py          # the pictures and pages into generated/
$ uv run docs/wiring/tt-fpga/render.py       # the PNGs (needs google-chrome-stable or chromium)
$ uv run --no-project --with pytest --with pillow==12.3.0 --with fonttools==4.65.0 pytest docs/wiring/tt-fpga
$ git add docs/wiring/tt-fpga
```

Edit `wiring.toml`, never a generated file. Run the tests of this directory on their own, as above: its
modules have the same names as the Acorn generator's (`wiring`, `tables`), so one pytest run cannot hold both.

## What the pages may and may not say

- A wire is printed as *measured* only when a `[[measurements]]` entry covers it, and that entry must carry its
  date, its place and the record it was carried from. Nothing is measured by being written here: add an entry
  only for a measurement that was made, with the record that shows it.
- A fact nobody has checked says so, in `[sources]`, in those words.
- A measurement's `dates` (and `[uart].checked`'s `date`) are TOML dates, unquoted, and its `links` are its
  records: each a file of this repository or a GitHub page of ours (`docs/diagrams/review.py` checks them).
- The line after each generated fragment's banner is its review line (see the Acorn wiring README, "The review
  line of each fragment"). `review_marks.py` dates a pin table only when a measurement covers every wire it
  prints and it prints nothing nobody has verified on a board; otherwise the line says why not.
- The picture is a diagram. What is printed beside each connector, and where pin 1 is, is known only from the
  two makers' documents (`[[facts]]` in `wiring.toml`, each with its source), not from a board of ours; the
  pages say so rather than guess. The gold square marks pin 1. The picture marks it, and says to find each
  pin 1 by its marking first (`picture.PIN_1_SHORT`); every page prints the whole of `picture.PIN_1` under it,
  which says where Tiny Tapeout's KiCad files put it. When someone reads it off a board, record it in `wiring.toml` with its
  date, draw it, and take the warning off.
- The rule: an FPGA on a demo board is loaded by streaming only, and no code of ours may write, replace or
  delete a file on a demo board. `tables.STREAMING` prints the rule on every page that mentions loading, and
  claims as fact only what this repository holds: its own loader and tests do not.
- A measurement's dates are printed under each table; where and how it was made is printed once, on the
  sources page.
