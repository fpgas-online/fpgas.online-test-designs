#!/usr/bin/env python3
"""Install packages from the distribution's own archive, refreshing only its apt sources (issue #479).

    python3 scripts/apt_install.py PACKAGE...

Every package our build jobs install comes from Ubuntu's own archive, and no workflow adds an apt source, but a
plain `apt-get update` refreshes every source the runner image ships: on 25 Dec 2026 the image's Microsoft source
was unreachable and a build failed before doing any of its own work. This script finds the source files whose every
URI is an Ubuntu archive host, and runs `apt-get update` and `apt-get install -y` with apt pointed at those files
only (Dir::Etc::SourceList and Dir::Etc::SourceParts). The other files are named and left alone.

It stops, without installing, if no file is the archive's, or if a file mixes the archive with another source (it
cannot keep half a file). If the image ever moves its archive sources somewhere else, apt finds nothing to install
from and says "Unable to locate package": a loud failure, not a quiet one. Standard library only; it runs apt
through sudo unless it is root.
"""

import os
import pathlib
import subprocess
import sys
import tempfile
import urllib.parse

APT_ETC = pathlib.Path("/etc/apt")
# archive.ubuntu.com and its country and cloud mirrors (azure.archive.ubuntu.com on GitHub's runners),
# security.ubuntu.com, and ports.ubuntu.com for other architectures.
ARCHIVE_SUFFIXES = ("archive.ubuntu.com", "security.ubuntu.com", "ports.ubuntu.com")


def uris(path):
    """The URIs of one apt source file, in either format: one-line (.list) or deb822 (.sources)."""
    found = []
    for raw in path.read_text().splitlines():
        # A one-line file takes "#" as a comment anywhere; deb822 only at the start of a line.
        line = raw.strip() if path.suffix == ".sources" else raw.split("#", 1)[0].strip()
        if line.startswith("#"):
            continue
        if path.suffix == ".sources":
            key, _, value = line.partition(":")
            if key.strip().lower() == "uris":
                found += value.split()
        elif line.startswith(("deb ", "deb-src ")):
            found += [word for word in line.split() if "://" in word][:1]
    return found


def is_archive(uri):
    host = (urllib.parse.urlsplit(uri).hostname or "").lower()
    return any(host == s or host.endswith("." + s) for s in ARCHIVE_SUFFIXES)


def archive_files(etc=APT_ETC):
    """The source files that are the archive's, and the others; SystemExit on a file that mixes them."""
    parts = etc / "sources.list.d"
    files = [etc / "sources.list", *sorted(parts.glob("*.list")), *sorted(parts.glob("*.sources"))]
    ours, others = [], []
    for path in files:
        if not path.is_file():
            continue
        found = uris(path)
        if not found:
            continue
        kinds = {is_archive(u) for u in found}
        if kinds == {True}:
            ours.append(path)
        elif kinds == {False}:
            others.append(path)
        else:
            sys.exit(f"apt_install.py: {path} mixes Ubuntu's archive with other sources ({', '.join(found)}): stopping")
    if not ours:
        sys.exit(f"apt_install.py: no apt source file under {etc} is Ubuntu's archive: stopping")
    return ours, others


def main(packages):
    if not packages:
        sys.exit("usage: apt_install.py PACKAGE...")
    ours, others = archive_files()
    print("apt sources refreshed:", " ".join(map(str, ours)))
    print("apt sources left alone (issue #479):", " ".join(map(str, others)) or "none")
    sudo = [] if os.geteuid() == 0 else ["sudo"]
    with tempfile.TemporaryDirectory() as parts:
        for i, path in enumerate(ours):
            os.symlink(path, os.path.join(parts, f"{i:02d}-{path.name}"))  # keeps the suffix, which gives the format
        apt = [*sudo, "apt-get", "-o", "Dir::Etc::SourceList=/dev/null", "-o", f"Dir::Etc::SourceParts={parts}"]
        subprocess.run([*apt, "update"], check=True)
        subprocess.run([*apt, "install", "-y", *packages], check=True)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except subprocess.CalledProcessError as e:
        sys.exit(f"apt_install.py: {' '.join(e.cmd)} failed with exit status {e.returncode}")
