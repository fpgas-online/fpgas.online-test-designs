#!/usr/bin/env python3
"""Compare two builds of one commit and say whether they came out the same (issue #471).

Each build directory holds what .github/workflows/reproducible-build.yml saved from one build:

    rc          the build command's exit status
    build.log   everything the build printed
    out/        a copy of the design's build directory (gateware/ and software/)

The builds are the same when all of these match:

* the exit status (a build that fails timing the same way twice is reproducible too);
* the BIOS image, ``out/software/bios/bios.bin``, when the design has a BIOS;
* the Yosys netlist, ``out/gateware/<top>.json``, and the cell counts Yosys printed;
* nextpnr's routed design, ``out/gateware/<top>_routed.json``, when timing was met;
* every ``Max frequency for clock`` line nextpnr printed, seed by seed, and each seed retry;
* the bitstream's configuration data, ``out/gateware/*.bit`` from its sync word on, when both builds made one.
  The header before it is not compared: prjxray's xc7frames2bit writes the time of the build into it (fields
  'c' and 'd', ``absl::Now()``), so no two builds' .bit files are the same byte for byte.

The Verilog and FASM are listed too, for information: the Verilog carries LiteX's "generated on" comment,
which no tool reads.

Exit status: 0 the same, 1 different, 2 a build directory is missing something it must have.
"""

import argparse
import hashlib
import pathlib
import re
import sys

CELLS = re.compile(r"^\s*Number of cells:\s+(\d+)\s*$")
FMAX = re.compile(r"Max frequency for clock\s+'([^']+)':\s+([\d.]+) MHz \((PASS|FAIL) at ([\d.]+) MHz\)")
RETRY = re.compile(r"timing not met with nextpnr seed (\d+)")


class Incomplete(Exception):
    pass


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


SYNC = bytes.fromhex("AA995566")


def _bitstream_data_sha256(path):
    """The hash of a Xilinx .bit file from its sync word on: the configuration data, without the dated header."""
    data = path.read_bytes()
    at = data.find(SYNC)
    if at < 0:
        raise Incomplete(f"{path}: no sync word AA995566: not a 7-series bitstream?")
    return hashlib.sha256(data[at:]).hexdigest()


def _one(out, pattern, required):
    found = sorted(out.glob(pattern))
    if len(found) > 1:
        raise Incomplete(f"{out}: more than one {pattern}: {', '.join(p.name for p in found)}")
    if not found:
        if required:
            raise Incomplete(f"{out}: no {pattern}")
        return None
    return found[0]


def read_build(directory):
    """Return what is compared for one build directory, as a dict of name -> value."""
    d = pathlib.Path(directory)
    rc_file, log_file, out = d / "rc", d / "build.log", d / "out"
    for p in (rc_file, log_file, out):
        if not p.exists():
            raise Incomplete(f"{d}: no {p.name}")
    rc = int(rc_file.read_text().strip())
    log = log_file.read_text(errors="replace").splitlines()
    cells = [int(m[1]) for line in log if (m := CELLS.match(line))]
    if not cells:
        raise Incomplete(f"{log_file}: no 'Number of cells' line: did Yosys run?")
    fmax = [f"{m[1]} {m[2]} MHz {m[3]} at {m[4]}" for line in log if (m := FMAX.search(line))]
    if not fmax:
        raise Incomplete(f"{log_file}: no 'Max frequency for clock' line: did nextpnr run?")
    build = {
        "exit status": rc,
        "cell counts": cells,
        "seed retries": [int(m[1]) for line in log if (m := RETRY.search(line))],
        "max frequency lines": fmax,
    }
    jsons = sorted(out.glob("gateware/*.json"))
    netlists = [p for p in jsons if not p.name.endswith("_routed.json")]
    routed = [p for p in jsons if p.name.endswith("_routed.json")]
    if len(netlists) != 1 or len(routed) > 1:
        raise Incomplete(
            f"{out}: expected one netlist and at most one routed design: {', '.join(p.name for p in jsons)}"
        )
    if rc == 0 and not routed:
        raise Incomplete(f"{out}: the build succeeded but left no gateware/*_routed.json")
    build["netlist sha256"] = _sha256(netlists[0])
    build["routed design sha256"] = _sha256(routed[0]) if routed else None
    bios = out / "software" / "bios" / "bios.bin"
    build["bios.bin sha256"] = _sha256(bios) if bios.exists() else None
    bit = _one(out, "gateware/*.bit", required=(rc == 0))
    build["bitstream data sha256"] = _bitstream_data_sha256(bit) if bit else None
    build["bit file sha256 (information)"] = _sha256(bit) if bit else None
    for suffix in ("v", "fasm"):
        f = _one(out, f"gateware/*.{suffix}", required=False)
        build[f"{suffix} sha256 (information)"] = _sha256(f) if f else None
    return build


def compare(a, b):
    """Return (same, rows): rows are (name, value a, value b, verdict) for every compared item."""
    rows, same = [], True
    for name in a:
        va, vb = a[name], b[name]
        if name.endswith("(information)"):
            verdict = "same" if va == vb else "differs (not compared)"
        elif va is None and vb is None:
            verdict = "neither build made one"
        else:
            verdict = "same" if va == vb else "differs"
        if verdict == "differs":
            same = False
        rows.append((name, va, vb, verdict))
    return same, rows


def _show(value):
    if isinstance(value, list):
        if not value:
            return "none"
        if all(isinstance(v, int) for v in value):
            return ", ".join(map(str, value))
        return f"{len(value)} lines"
    return "none" if value is None else str(value)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("first", help="the first build's directory")
    parser.add_argument("second", help="the second build's directory")
    args = parser.parse_args(argv)
    try:
        a, b = read_build(args.first), read_build(args.second)
    except Incomplete as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    same, rows = compare(a, b)
    print("| item | first build | second build | verdict |")
    print("|---|---|---|---|")
    for name, va, vb, verdict in rows:
        print(f"| {name} | {_show(va)} | {_show(vb)} | {verdict} |")
    if a["max frequency lines"] != b["max frequency lines"]:
        print("\nMax frequency lines, first build then second:")
        for line in a["max frequency lines"]:
            print(f"  1: {line}")
        for line in b["max frequency lines"]:
            print(f"  2: {line}")
    if not same:
        print("\nThe two builds are DIFFERENT: something in the flow still varies from build to build.")
    elif a["exit status"] == 0:
        print("\nThe two builds are the same, and both succeeded.")
    else:
        print(
            f"\nThe two builds are the same: both failed the same way (exit status {a['exit status']}). "
            "A reproducible build can be reproducibly failing."
        )
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main())
