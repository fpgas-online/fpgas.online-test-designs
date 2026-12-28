#!/usr/bin/env python3
"""Install apt packages; an update failure that is only a source we install nothing from does not fail the job (#479).

    python3 scripts/apt_install.py PACKAGE...
    python3 scripts/apt_install.py --from-archives DIR PACKAGE...

Every package our build jobs install comes from Ubuntu's archive, but `apt-get update` refreshes every source the
runner image ships, and fails if any one of them fails: on 25 Dec 2026 the image's Microsoft source was unreachable
and a build failed before doing any of its own work. This script runs `apt-get update` as before, and if it fails,
goes on to `apt-get install -y` only when apt's own output shows all three of:

1. every failed fetch ("Err:" line) is from a host that is not Ubuntu's archive (archive.ubuntu.com and its
   mirrors, security.ubuntu.com, ports.ubuntu.com) and not any host in a mirror list the sources use
   (GitHub's runners reach the archive through `mirror+file:/etc/apt/apt-mirrors.txt`);
2. every "E:" or "W:" line names only such a failed source (and no host of the archive or its mirrors anywhere in
   it), or is apt's summary of failed downloads;
3. every release of the archive's sources that `apt-get indextargets` lists (the releases apt already holds lists
   for: on GitHub's runners the image comes with them) has a "Hit:" or "Get:" line for its InRelease file from the
   archive or one of its mirrors in this run: the archive was refreshed, not merely not named. If it lists none of
   the archive's releases, the failure is not excused.

It then prints a ::warning naming the sources that failed. Anything else (another exit status, a line it cannot
attribute, an archive release not refreshed) fails the step as a plain `apt-get update` did, with apt's output kept.
It never chooses which sources apt reads, so a runner image whose layout it does not know behaves as before.
Standard library only; it runs apt through sudo unless it is root.

With `--from-archives DIR` (CI's install-toolchains action, issue #453) it runs no `apt-get update`, because
scripts/apt_deb_cache.py has run it (through update() here) earlier in the same step and has checked every .deb in
DIR against the signed index; it then installs from DIR with `--no-download`, so a file missing from DIR fails the
install instead of being fetched from a mirror.
"""

import os
import pathlib
import re
import subprocess
import sys
import urllib.parse

ARCHIVE_SUFFIXES = ("archive.ubuntu.com", "security.ubuntu.com", "ports.ubuntu.com")
# apt's summary when it used old index files for a source that failed; it names no source. apt prints it as W: or,
# when a source's index itself failed (apt 3.0.4: a 404 for a flat repository's Packages), as E:.
SUMMARY = "Some index files failed to download. They have been ignored, or old ones used instead."
SUMMARY_LINES = {"W: " + SUMMARY, "E: " + SUMMARY}
URL = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s'\"]+|\b(?:mirror\+)?file:/[^\s'\"]*")
HOSTNAME = re.compile(r"\b[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+\b")
FETCH = re.compile(r"^(Get|Hit|Ign|Err):\d+\s+(\S+)\s+(\S+)(?:\s+(\S+))?")
QUIET = ("Reading package lists", "Building dependency tree", "Reading state information", "Fetched ", "N: ")


def host(url):
    return (urllib.parse.urlsplit(url).hostname or "").lower()


def is_archive_host(name):
    return any(name == s or name.endswith("." + s) for s in ARCHIVE_SUFFIXES)


def from_source(url, source):
    """Whether url is the source's URI or under it (not merely a string that starts with it)."""
    return url == source or url.startswith(source.rstrip("/") + "/")


def mirror_hosts(sites, read=lambda path: pathlib.Path(path).read_text()):
    """Every host in the mirror lists that `mirror+file:` sites name."""
    hosts = set()
    for site in sites:
        if site.startswith("mirror+file:"):
            for line in read(site.removeprefix("mirror+file:")).splitlines():
                words = line.split("#", 1)[0].split()
                if words:
                    hosts.add(host(words[0]))
    return hosts


def excuse(output, targets, mirrors):
    """(excused, failed source URLs, reason). targets: the (site, release) pairs `apt-get indextargets` lists."""

    def ours(url):
        return url.startswith("mirror+file:") or is_archive_host(host(url)) or host(url) in mirrors

    failed, refreshed, in_err = [], set(), False
    for line in output.splitlines():
        if not line.strip():
            continue
        if line[0].isspace():
            if in_err:
                continue  # the detail of the Err line above
            return False, failed, f"a line apt printed that this script cannot attribute: {line.strip()!r}"
        in_err = False
        m = FETCH.match(line)
        if m:
            kind, url, release, what = m.groups()
            if kind == "Err":
                if ours(url) or not host(url):
                    return False, failed, f"a fetch from Ubuntu's archive or its mirrors failed: {line!r}"
                failed.append(url)
                in_err = True
            elif kind in ("Get", "Hit") and what == "InRelease" and ours(url):
                refreshed.add(release)
            continue
        if line.startswith(("E: ", "W: ")):
            if line in SUMMARY_LINES:
                continue
            urls = URL.findall(line)
            named = any(is_archive_host(h) or h in mirrors for h in HOSTNAME.findall(line.lower()))
            if named or not urls or not all(any(from_source(u, f) for f in failed) for u in urls):
                return False, failed, f"an apt message that does not name only a failed outside source: {line!r}"
            continue
        if line.startswith(QUIET):
            continue
        return False, failed, f"a line apt printed that this script cannot attribute: {line!r}"
    if not failed:
        return False, failed, "apt-get update failed, but no fetch failed: not a source outage"
    releases = {release for site, release in targets if ours(site)}
    if not releases:
        return False, failed, "apt-get indextargets lists no release of Ubuntu's archive"
    missing = sorted(releases - refreshed)
    if missing:
        return False, failed, f"the archive's {', '.join(missing)} was not refreshed in this run (no Hit/Get line)"
    return True, failed, ""


def sudo():
    return [] if os.geteuid() == 0 else ["sudo"]


def update():
    """`apt-get update`, with its output printed; a failure stops the script unless excuse() excuses it (#479)."""
    update = subprocess.run([*sudo(), "apt-get", "update"], capture_output=True, text=True)
    output = update.stdout + update.stderr
    print(output, end="", flush=True)
    if update.returncode != 0:
        if update.returncode != 100:
            sys.exit(f"apt_install.py: apt-get update failed with exit status {update.returncode}")
        listed = subprocess.run(
            ["apt-get", "indextargets", "--format", "$(SITE) $(RELEASE)"], capture_output=True, text=True, check=True
        ).stdout
        targets = sorted({tuple(line.split()[:2]) for line in listed.splitlines() if len(line.split()) >= 2})
        ok, failed, reason = excuse(output, targets, mirror_hosts({site for site, _ in targets}))
        if not ok:
            sys.exit(f"apt_install.py: apt-get update failed (exit status 100), not only on outside sources: {reason}")
        print(
            "::warning title=apt source we install nothing from failed (issue #479)::"
            f"apt-get update failed only on {', '.join(failed)}; Ubuntu's archive was refreshed, so installing",
            flush=True,
        )


def archive_options(archives):
    """apt's options for keeping its .deb files in archives (a directory of the runner user's) and leaving them there
    after an install, whatever the image's apt configuration says (issue #453)."""
    return ["-o", f"Dir::Cache::archives={archives}", "-o", "APT::Keep-Downloaded-Packages=true"]


def install(packages, archives=None):
    """`apt-get install -y`; with archives, only from the .deb files in that directory (`--no-download`)."""
    if archives is None:
        subprocess.run([*sudo(), "apt-get", "install", "-y", *packages], check=True)
    else:
        subprocess.run(
            [*sudo(), "apt-get", *archive_options(archives), "install", "-y", "--no-download", *packages], check=True
        )


def main(argv):
    archives = None
    if argv[:1] == ["--from-archives"]:
        if len(argv) < 2:
            sys.exit("usage: apt_install.py [--from-archives DIR] PACKAGE...")
        archives, argv = argv[1], argv[2:]
    packages = argv
    if not packages or any(p.startswith("-") for p in packages):
        sys.exit("usage: apt_install.py [--from-archives DIR] PACKAGE...")
    if archives is None:
        update()
    install(packages, archives)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except subprocess.CalledProcessError as e:
        sys.exit(f"apt_install.py: {' '.join(e.cmd)} failed with exit status {e.returncode}")
