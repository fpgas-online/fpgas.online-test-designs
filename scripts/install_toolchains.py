#!/usr/bin/env python3
"""Install the FPGA toolchains: the script CI's build jobs and `make install-toolchains` run.

    python3 scripts/install_toolchains.py KIND...
    python3 scripts/install_toolchains.py --apt-archives DIR KIND...

KIND is one or more of:

- `openxc7`: the Xilinx 7-series flow. Yosys from apt, then the openXC7 snap, version 0.8.2, downloaded from
  openXC7's release, installed with `snap install --classic --dangerous`, and the four snap aliases LiteX calls:
  `nextpnr-xilinx`, `fasm2frames`, `xc7frames2bit` and `bbasm`.
- `ice40`: the Lattice iCE40 flow, from apt: `yosys`, `nextpnr-ice40` and `fpga-icestorm`.
- `riscv`: the cross compiler for the designs with a CPU, from apt: `gcc-riscv64-unknown-elf` and
  `picolibc-riscv64-unknown-elf`.

`make install-toolchains` installs all three. Each CI build job installs only what its design needs; the PCIe
Enumeration build's container jobs install none, their toolchain is the pinned regymm/openxc7 image (issue #488: until
then the Makefile unpacked the snap into .venv/toolchains/ and pointed nothing at the data inside it, so its builds
read the system snap anyway, and CI's install was copied into every job by hand).

The apt packages go through scripts/apt_install.py (issue #479), all in one call, in the order the kinds are
listed here. The snap is downloaded into a fresh directory in the current directory and removed after the
install. It needs Ubuntu's apt archive (or one with the same package names), snapd, and sudo unless it is run
as root. CI proves it on GitHub's ubuntu-latest image; no other system is tested.
Standard library only, so it runs before uv or any Python environment exists.

`--apt-archives DIR` is for CI's .github/actions/install-toolchains only (issue #453): the apt packages are installed
from the .deb files in DIR, which scripts/apt_deb_cache.py has restored or downloaded and checked against the
signed index in the same step, with no second `apt-get update` and nothing downloaded from a mirror
(`apt_install.py --from-archives`). Without it, nothing changes: `make install-toolchains` uses no cache.
"""

import http.client
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

REPO = pathlib.Path(__file__).resolve().parents[1]

OPENXC7_VERSION = "0.8.2"
OPENXC7_SNAP = f"openxc7_{OPENXC7_VERSION}_amd64.snap"
OPENXC7_URL = f"https://github.com/openXC7/openXC7-snap/releases/download/{OPENXC7_VERSION}/{OPENXC7_SNAP}"
# wget, which CI used before #488, retries a failed download (20 tries) and gives up on a read that stalls for 900 s.
DOWNLOAD_ATTEMPTS = 5
READ_TIMEOUT = 300
# The snap's commands, by the names LiteX's openXC7 flow runs them under.
OPENXC7_ALIASES = ("nextpnr-xilinx", "fasm2frames", "xc7frames2bit", "bbasm")

APT = {
    "openxc7": ("yosys",),
    "ice40": ("yosys", "nextpnr-ice40", "fpga-icestorm"),
    "riscv": ("gcc-riscv64-unknown-elf", "picolibc-riscv64-unknown-elf"),
}
KINDS = tuple(APT)


def apt_packages(kinds):
    """Every kind's apt packages, in the order of KINDS and then of each kind's list, each once."""
    packages = []
    for kind in KINDS:
        if kind in kinds:
            packages += [p for p in APT[kind] if p not in packages]
    return packages


def _sudo():
    return [] if os.geteuid() == 0 else ["sudo"]


def _run(argv):
    print("+ " + " ".join(argv), flush=True)
    subprocess.run(argv, check=True)


def download(url, to, attempts=DOWNLOAD_ATTEMPTS, sleep=time.sleep):
    """Download url to the file to, as `wget -q` did: a read that stalls for READ_TIMEOUT seconds, or a dropped
    connection, is retried from the start, up to attempts times in all, then the error stops the install."""
    for attempt in range(1, attempts + 1):
        print(f"+ download {url} (attempt {attempt} of {attempts})", flush=True)
        try:
            with urllib.request.urlopen(url, timeout=READ_TIMEOUT) as response, to.open("wb") as out:
                shutil.copyfileobj(response, out)
            return
        # URLError, a timeout and a reset are OSErrors; a body cut short is http.client.IncompleteRead.
        except (OSError, http.client.HTTPException) as e:
            if attempt == attempts:
                raise
            print(f"download failed: {e}; trying again in {attempt * 10} s", flush=True)
            sleep(attempt * 10)


def install_openxc7_snap():
    if shutil.which("snap") is None:
        sys.exit("install_toolchains.py: openxc7 needs snapd (the `snap` command), which is not installed")
    with tempfile.TemporaryDirectory(prefix=".openxc7-snap-", dir=pathlib.Path.cwd()) as where:
        snap = pathlib.Path(where) / OPENXC7_SNAP
        download(OPENXC7_URL, snap)
        _run([*_sudo(), "snap", "install", "--classic", "--dangerous", str(snap)])
    for alias in OPENXC7_ALIASES:
        _run([*_sudo(), "snap", "alias", f"openxc7.{alias}", alias])


def main(argv=None):
    kinds = sys.argv[1:] if argv is None else argv
    archives = []
    if kinds[:1] == ["--apt-archives"]:
        if len(kinds) < 2:
            sys.exit("usage: install_toolchains.py [--apt-archives DIR] KIND...")
        archives, kinds = ["--from-archives", kinds[1]], kinds[2:]
    unknown = [k for k in kinds if k not in KINDS]
    if not kinds or unknown:
        sys.exit(f"usage: install_toolchains.py KIND... (KIND: {', '.join(KINDS)}); got {' '.join(kinds) or 'none'}")
    _run([sys.executable, str(REPO / "scripts" / "apt_install.py"), *archives, *apt_packages(kinds)])
    if "openxc7" in kinds:
        install_openxc7_snap()


if __name__ == "__main__":
    main()
