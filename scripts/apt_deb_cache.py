#!/usr/bin/env python3
"""Cache the toolchains' .deb files between CI runs, trusting no file the signed apt index does not vouch for (#453).

    python3 scripts/apt_deb_cache.py resolve DIR KIND...
    python3 scripts/apt_deb_cache.py check DIR HIT

.github/actions/install-toolchains runs it around actions/cache, so that a build job takes its apt packages from
GitHub's cache instead of from a mirror (in Dec 2026 slow mirrors stalled the install until its time limit, #449,
#452, #453). `make install-toolchains` does not use it.

`resolve` runs `apt-get update` once (scripts/apt_install.py's update(), with its excuse for outside sources) and
asks apt which .deb files it would download for the kinds' packages (`apt-get --print-uris`, against an empty
archives directory, because apt leaves out a file it already has, whether that file is good or not). For each file it
reads the `Filename:`, `Size:` and `SHA256:` that `apt-cache show NAME=VERSION` gives: they come from the Packages
index, which `apt-get update` checked against the signed InRelease. It writes that list to DIR.manifest.json and
the cache key to $GITHUB_OUTPUT as `key`:

    apt-debs-g<GENERATION>-<ImageOS>-<ImageVersion>-<sha256 of the sorted file names>

The job is not in the key, so jobs that install the same files share one entry. A new version of any file is a new
key. ImageOS and ImageVersion are set on GitHub's runners; without them there is no key and the step fails.

`check` runs after actions/cache/restore, with HIT its `cache-hit` output. apt does not check a cached .deb's hash
(it took a same-size file with one byte changed, issue #453), so this script checks every one itself:

- on a hit: DIR must hold exactly the listed files, each with the index's size and sha256, or the step fails.
  Nothing is downloaded.
- on a miss: apt downloads the files into DIR (`--download-only`); then DIR is checked the same way, and only if
  every file matches is `save=true` written to $GITHUB_OUTPUT, for actions/cache/save.

A file that does not match fails the step with a ::error naming the file, both hashes and sizes, and the cache key;
nothing falls back to a download. A bad entry in the cache is abandoned by raising GENERATION below.
Standard library only; it runs apt through sudo unless it is root.
"""

import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import urllib.parse

import apt_install
import install_toolchains

# The cache generation: raise it by a pull request to abandon every existing entry.
GENERATION = 1

HERE = pathlib.Path(__file__).resolve()
REPO = HERE.parents[1]
PRINT_URI = re.compile(r"^'(?P<uri>[^']+)' (?P<file>\S+\.deb) (?P<size>\d+) \S+$")
DEB = re.compile(r"^(?P<name>[^_]+)_(?P<version>[^_]+)_(?P<arch>[^_]+)\.deb$")
# The runner image's name and version, as GitHub's runners set them in the environment.
IMAGE = ("ImageOS", "ImageVersion")
# What apt itself makes in its archives directory besides the .deb files; the cache keeps only DIR/*.deb.
APT_OWN = {"lock", "partial"}


class Failed(Exception):
    """A check that failed; its text is the ::error message."""


def generation_line():
    """Where GENERATION is set, as `scripts/apt_deb_cache.py, line N`, read from this file."""
    for n, line in enumerate(HERE.read_text().splitlines(), 1):
        if line.startswith("GENERATION = "):
            return f"{HERE.relative_to(REPO)}, line {n}"
    raise Failed(f"{HERE} sets no GENERATION")


def cache_key(files, image_os, image_version, generation=GENERATION):
    """The cache key for these .deb file names (in any order)."""
    if not image_os or not image_version:
        raise Failed(
            "ImageOS and ImageVersion must both be set (GitHub's runners set them); got"
            f" ImageOS={image_os!r} ImageVersion={image_version!r}: no cache key without the runner image"
        )
    digest = hashlib.sha256("\n".join(sorted(files)).encode()).hexdigest()
    return f"apt-debs-g{generation}-{image_os}-{image_version}-{digest}"


def _run(argv, **kwargs):
    print("+ " + " ".join(argv), flush=True)
    return subprocess.run(argv, check=True, **kwargs)


def print_uris(packages):
    """[(uri, file name, size)] of every .deb apt would download for packages, asked against an empty archives
    directory so that no file is left out for being there already."""
    with tempfile.TemporaryDirectory(prefix="apt-debs-empty-") as empty:
        out = _run(
            ["apt-get", "-o", f"Dir::Cache::archives={empty}", "--print-uris", "-qq", "-y", "install", *packages],
            capture_output=True,
            text=True,
        ).stdout
    found = []
    for line in out.splitlines():
        m = PRINT_URI.match(line)
        if not m:
            raise Failed(f"apt-get --print-uris printed a line this script cannot read: {line!r}")
        found.append((m["uri"], m["file"], int(m["size"])))
    return found


def index_entry(uri, file, size):
    """{file, name, version, filename, size, sha256} for one .deb, from `apt-cache show NAME=VERSION`: the stanza
    whose Filename has the URI's basename. Two stanzas for it (the same file in two suites) must agree."""
    m = DEB.match(file)
    if not m:
        raise Failed(f"apt named a .deb whose name this script cannot read: {file}")
    name, version = m["name"], urllib.parse.unquote(m["version"])
    basename = urllib.parse.unquote(uri.rsplit("/", 1)[-1])
    out = subprocess.run(["apt-cache", "show", f"{name}={version}"], capture_output=True, text=True, check=True).stdout
    matches = set()
    for stanza in out.split("\n\n"):
        fields = dict(re.findall(r"^([A-Za-z0-9-]+): ?(.*)$", stanza, re.MULTILINE))
        if fields.get("Version") == version and fields.get("Filename", "").rsplit("/", 1)[-1] == basename:
            matches.add((fields["Filename"], int(fields.get("Size", "-1")), fields.get("SHA256", "")))
    if len(matches) != 1:
        raise Failed(
            f"apt-cache show {name}={version} gives {len(matches)} different index entries for {basename}"
            f" ({sorted(matches)}); this script needs exactly one"
        )
    ((filename, index_size, sha256),) = matches
    if index_size != size or not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise Failed(
            f"{file}: apt-get --print-uris gives size {size}, the index Size {index_size} and SHA256 {sha256!r}"
        )
    return {"file": file, "name": name, "version": version, "filename": filename, "size": size, "sha256": sha256}


def manifest_path(where):
    return where.with_name(where.name + ".manifest.json")


def _output(**values):
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        raise Failed("GITHUB_OUTPUT is not set: this script is for a GitHub Actions step")
    with open(path, "a") as out:
        for k, v in values.items():
            out.write(f"{k}={v}\n")


def resolve(where, kinds):
    unknown = [k for k in kinds if k not in install_toolchains.KINDS]
    if not kinds or unknown:
        raise Failed(f"kinds must be some of {', '.join(install_toolchains.KINDS)}; got {' '.join(kinds) or 'none'}")
    image = [os.environ.get(name) for name in IMAGE]
    cache_key([], *image)  # fails before apt runs if either is unset
    packages = install_toolchains.apt_packages(kinds)
    apt_install.update()
    entries = [index_entry(*found) for found in print_uris(packages)]
    key = cache_key([e["file"] for e in entries], *image)
    where.mkdir(parents=True, exist_ok=True)
    manifest_path(where).write_text(json.dumps({"key": key, "packages": packages, "debs": entries}, indent=1))
    print(f"apt-deb-cache: {len(entries)} .deb files for {' '.join(packages)}, cache key {key}", flush=True)
    _output(key=key)
    return key


def _sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def verify(where, manifest, restored):
    """Every listed .deb is in where with the index's size and sha256, and nothing else is (apt's lock file and
    partial/ directory aside: the cache keeps only where/*.deb). restored: whether the files came from the cache
    (then the remedy is a new generation)."""
    key, entries = manifest["key"], manifest["debs"]
    listed = {e["file"] for e in entries}
    origin = "restored from the cache" if restored else "downloaded by apt"
    remedy = (
        f"; the cache entry is not used: raise the cache generation ({generation_line()}) to abandon every entry"
        if restored
        else "; it is not saved to the cache"
    )
    present = {p.name for p in where.iterdir()} if where.is_dir() else set()
    extra = sorted(present - listed - APT_OWN)
    if extra:
        raise Failed(
            f"{where} holds files the resolved list does not ({', '.join(extra)}), {origin}; key {key}{remedy}"
        )
    missing = sorted(listed - present)
    if missing:
        raise Failed(f"{where} lacks {', '.join(missing)}, which should have been {origin}; key {key}{remedy}")
    for e in entries:
        path = where / e["file"]
        size, sha256 = path.stat().st_size, _sha256(path)
        if (size, sha256) != (e["size"], e["sha256"]):
            raise Failed(
                f"{e['file']} ({origin}) does not match the signed index ({e['filename']}): sha256 expected"
                f" {e['sha256']}, got {sha256}; size expected {e['size']}, got {size}; key {key}{remedy}"
            )
    print(f"apt-deb-cache: all {len(entries)} .deb files in {where} match the signed index ({origin})", flush=True)


def check(where, hit):
    manifest = json.loads(manifest_path(where).read_text())
    if hit == "true":
        verify(where, manifest, restored=True)
        _output(save="false")
        return
    if not manifest["debs"]:
        print("apt-deb-cache: apt has nothing to download for these packages; nothing to cache", flush=True)
        _output(save="false")
        return
    where.mkdir(parents=True, exist_ok=True)
    stale = sorted(p.name for p in where.iterdir() if p.name not in APT_OWN)
    if stale:
        raise Failed(f"{where} is not empty on a cache miss ({', '.join(stale)}); key {manifest['key']}")
    _run(
        [
            *apt_install.sudo(),
            "apt-get",
            *apt_install.archive_options(where),
            "--download-only",
            "install",
            "-y",
            *manifest["packages"],
        ]
    )
    verify(where, manifest, restored=False)
    _output(save="true")


def main(argv):
    try:
        if len(argv) >= 3 and argv[0] == "resolve":
            resolve(pathlib.Path(argv[1]), argv[2:])
        elif len(argv) == 3 and argv[0] == "check":
            check(pathlib.Path(argv[1]), argv[2])
        else:
            sys.exit("usage: apt_deb_cache.py resolve DIR KIND... | apt_deb_cache.py check DIR HIT")
    except Failed as e:
        print(f"::error title=apt .deb cache (issue #453)::{e}", flush=True)
        sys.exit(f"apt_deb_cache.py: {e}")
    except subprocess.CalledProcessError as e:
        sys.exit(f"apt_deb_cache.py: {' '.join(e.cmd)} failed with exit status {e.returncode}")


if __name__ == "__main__":
    main(sys.argv[1:])
