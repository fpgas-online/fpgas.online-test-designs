#!/usr/bin/env python3
"""Upload a build's debs to that build's own GitHub release, `build-<version>`.

Every push to main gets a release of its own, tagged `build-<X.Y.postN>` at the commit that was built
(mithro/apt-repo-action docs/packaging.md, "GitHub Releases"). fpgas-online/apt reads every release of this
repository and pulls each `<package>_<version>_<arch>.deb` it does not have yet.

  * The tag is never `v*`: `vX.Y` is a series tag, made by hand, and the version is `git describe` against
    it. The tag ruleset must admit `refs/tags/build-*`.
  * Several workflows upload to one build's release (collect-bitstreams.yml, acorn-litepcie.yml). Whichever
    finishes first creates it; the other finding it already there is not a failure.
  * A published file is never replaced, and never published twice: a deb whose name any release of this
    repository already carries is left out. A rebuild's bytes differ (build times), and an apt repository
    that already pulled a (package, version) must not find other bytes under the same name. So a package
    that did not change with this push (its version comes from something else: a pinned release, the last
    commit that changed the driver) stays on the release that first carried it.
  * Two runs of different commits are not serialised, so each checks again just before each upload, and
    after it: if an older release also has the file (the other run uploaded it meanwhile), the copy just
    uploaded is deleted. Both runs apply the same rule, so the copy on the oldest release is the one kept.
  * A refused GitHub request does not stop the publish (#546, #549). Every read goes through
    scripts/gh_api_retry.sh. Each write is repeatable: it is tried again only after a fresh listing shows that
    its effect is not there (a refused write may still have happened), up to GH_API_ATTEMPTS times. After a
    refused upload, a copy found on this release must be whole and this build's file; anything else stops
    the job, and nothing is deleted.
  * A copy of one of this run's files that is not whole (its state is not `uploaded`, or it has no size or
    digest) stops the job wherever it is found: at the start, before each upload and before keeping the
    oldest copy. It is never counted as published, never replaced and never deleted; a person decides (#551).
  * An asset is named as GitHub will store it: every character but letters, digits and `. _ + -` becomes a
    dot (`~` in a version does), so the names compared here are the names GitHub lists.

    GH_TOKEN=... python3 packaging/release.py dist/*.deb
"""

import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time

REPO = pathlib.Path(__file__).resolve().parents[1]
RETRY = REPO / "scripts" / "gh_api_retry.sh"
NOTES = (
    "The Debian packages build {version} of this repository published, built from {commit}. A package this "
    "build did not change is on the release that first carried its version. "
    "https://github.com/fpgas-online/apt collects them into https://fpgas.online/apt."
)


class ReleaseError(Exception):
    pass


class NotThisFile(ReleaseError):
    """A copy on this release that is not whole or holds other bytes: a stop for a person, not a refusal."""


def gh(*args):
    """One `gh` call. A read (`gh api`) goes through scripts/gh_api_retry.sh, which tries a refused call again and
    then fails loudly (#546, #549); its messages are passed on, so the job's log shows any retry. A write runs once:
    its caller makes it repeatable (see _repeat)."""
    read = args[0] == "api"
    run = subprocess.run(["bash", str(RETRY), *args[1:]] if read else ["gh", *args], capture_output=True, text=True)
    if read and run.stderr:
        sys.stderr.write(run.stderr)
    if run.returncode:
        lines = run.stderr.strip().splitlines()
        said = lines[-1] if read and lines else run.stderr.strip()  # a read's messages are in the log already
        raise ReleaseError(f"gh {' '.join(args[:3])}: {said}")
    return run.stdout


def _settings():
    """GH_API_ATTEMPTS and GH_API_PAUSE, read and refused as scripts/gh_api_retry.sh reads and refuses them."""
    attempts, pause = os.environ.get("GH_API_ATTEMPTS", "4"), os.environ.get("GH_API_PAUSE", "15")
    if not re.fullmatch(r"[1-9][0-9]*", attempts):
        raise ReleaseError(f"GH_API_ATTEMPTS must be a whole number above 0 with no leading 0, not {attempts!r}")
    if not re.fullmatch(r"0|[1-9][0-9]*", pause):
        raise ReleaseError(f"GH_API_PAUSE must be a whole number of seconds with no leading 0, not {pause!r}")
    return int(attempts), int(pause)


def _repeat(what, act, settled, sleep=time.sleep):
    """Run a write so that it can be repeated: `act()`, and after a refusal `settled()`, which looks again from a fresh
    listing, since a refused write may still have happened. Up to GH_API_ATTEMPTS attempts, GH_API_PAUSE s apart.

    Returns (True, None) when `act` succeeded, or (False, what settled() found) when it refused but its effect is
    there. Raises after the last attempt. A write is never repeated blindly: each of these fails on its own earlier
    success (a second create of one tag, an upload of an asset already there, a delete of one already gone)."""
    attempts, pause = _settings()
    for n in range(1, attempts + 1):
        try:
            act()
            return True, None
        except ReleaseError as e:
            last = e
        try:
            found = settled()
        except NotThisFile:
            raise
        except ReleaseError as e:
            raise ReleaseError(f"{what} was refused ({last}), and the look after it failed: {e}") from e
        if found:
            return False, found
        if n < attempts:
            print(f"{what}: attempt {n} of {attempts} failed ({last}); trying again in {pause} s", file=sys.stderr)
            sleep(pause)
    raise ReleaseError(f"{what} failed on all {attempts} attempts, {pause} s apart; the last error: {last}")


def repo_version(repo=REPO):
    """`X.Y` at a vX.Y tag, `X.Y.postN` N commits later: the version the debs of this commit carry."""
    run = subprocess.run(
        ["git", "-C", str(repo), "describe", "--tags", "--long", "--match", "v[0-9]*.[0-9]*"],
        capture_output=True,
        text=True,
    )
    if run.returncode:
        raise ReleaseError(f"git describe found no vX.Y tag (a shallow clone?): {run.stderr.strip()}")
    m = re.fullmatch(r"v(\d+)\.(\d+)-(\d+)-g[0-9a-f]+", run.stdout.strip())
    if not m:
        raise ReleaseError(f"unexpected git describe output {run.stdout.strip()!r}")
    major, minor, n = m.groups()
    return f"{major}.{minor}" if n == "0" else f"{major}.{minor}.post{n}"


def head_commit(repo=REPO):
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()


def stored_name(name):
    """The name GitHub gives an uploaded asset."""
    return re.sub(r"[^A-Za-z0-9._+-]", ".", name)


def named(debs):
    """{stored name: path}. Two files that would be stored under one name are an error, not a choice."""
    out = {}
    for deb in map(pathlib.Path, debs):
        name = stored_name(deb.name)
        if name in out:
            raise ReleaseError(f"{out[name]} and {deb} would both be stored as {name}")
        out[name] = deb
    return out


# Every listing reads every release, and each push to main adds one: the largest page keeps a listing to the
# fewest requests against GITHUB_TOKEN's hourly limit.
RELEASES = "repos/{owner}/{repo}/releases?per_page=100"
# One line of JSON a release. Each asset's state, size and digest say whether a copy on a release is whole and is
# this build's file.
LISTING = ".[] | {tag: .tag_name, created: .created_at, assets: [.assets[] | {name, state, size, digest}]}"


def releases(gh=gh):
    """Every release of this repository, oldest first: {tag, created, assets: [{name, state, size, digest}]}."""
    out = gh("api", RELEASES, "--paginate", "--jq", LISTING)
    return sorted(
        (json.loads(line) for line in out.splitlines() if line.strip()), key=lambda r: (r["created"], r["tag"])
    )


def whole(asset):
    """Whether a listed asset is a complete upload: the state exactly `uploaded`, a size above 0 and a sha256 digest.

    Anything else is not whole. GitHub's schema lists the states `uploaded` and `open`, but its upload endpoint's
    documentation names a third, `starter`, for "an empty asset" a failed upload may leave; so no list of bad states
    is kept here (#551)."""
    size, digest = asset.get("size"), asset.get("digest")
    return (
        asset.get("state") == "uploaded"
        and isinstance(size, int)
        and not isinstance(size, bool)
        and size > 0
        and isinstance(digest, str)
        and re.fullmatch(r"sha256:[0-9a-f]{64}", digest) is not None
    )


def stop_if_not_whole(listing, names, tag):
    """Stop the job if any release in `listing` carries one of `names` (this run's files) in a copy that is not whole.

    Such a copy is neither published nor absent: its name is taken, and only a person can say whether
    fpgas-online/apt already pulled those bytes. So nothing is deleted, replaced or uploaded; the error names every
    such copy and says what a person does. A broken asset of another name is left to the run that publishes it (#551).
    `tag` is this build's release, named in the error so that a person knows which run stopped."""
    names = set(names)
    broken = [(r["tag"], a) for r in listing for a in r["assets"] if a["name"] in names and not whole(a)]
    if not broken:
        return
    lines = []
    for where, a in broken:
        name = a["name"]
        # The apt check holds on any release: fpgas-online/apt reads every release, this build's own included.
        steps = [
            f"Look at {name} on the release {where}",
            f"before deleting, check whether fpgas-online/apt already pulled {name} from {where}, since it would then "
            "hold those bytes",
            "if it is a partial upload (GitHub's documentation says an asset left by a failed upload can be safely "
            "deleted), delete that asset by hand and run this job again",
        ]
        lines.append(
            f"release {where} carries an asset {name} that is not whole: state {a.get('state')}, size {a.get('size')}, "
            f"digest {a.get('digest')} (a whole asset has the state uploaded, a size and a sha256 digest). "
            + "; ".join(f"{n}. {s}" for n, s in enumerate(steps, 1))
            + "."
        )
    raise NotThisFile(
        "\n".join(lines) + f"\nNothing was deleted or replaced, and nothing more was uploaded by this run (for {tag})."
    )


def published(gh=gh):
    """The name of every asset that some release of this repository carries whole (packaging/acorn-litepcie/plan.py
    builds what is not in it). A name with only broken copies is not published: the run that builds it then stops on
    the broken copy in stop_if_not_whole, instead of leaving it on the release unnoticed (#551)."""
    return {a["name"] for r in releases(gh) for a in r["assets"] if whole(a)}


def carriers(name, gh=gh):
    """The tags of the releases carrying `name`, oldest first."""
    return [r["tag"] for r in releases(gh) if any(a["name"] == name for a in r["assets"])]


def _exists(tag, gh):
    """From the listing, not from a message: the tool on a runner may word a missing release otherwise."""
    return any(r["tag"] == tag for r in releases(gh))


def ensure_release(tag, version, commit, gh=gh, sleep=time.sleep):
    if _exists(tag, gh):
        return
    made, _ = _repeat(
        f"creating {tag}",
        lambda: gh(
            "release",
            "create",
            tag,
            "--prerelease",
            "--target",
            commit,
            "--title",
            f"Build {version}",
            "--notes",
            NOTES.format(version=version, commit=commit),
        ),
        lambda: _exists(tag, gh),
        sleep,
    )
    if made:
        print(f"created {tag} at {commit}")
    else:  # another workflow of this build made it first, or GitHub made it and the answer was lost
        print(f"{tag} exists: made meanwhile (by another workflow of this build, or by a refused attempt)")


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return "sha256:" + h.hexdigest()


def _where(name, tag, path, gh):
    """After a refused upload: "here" if this release carries `name` whole with this file's bytes, "elsewhere" if only
    another release carries it, None if no release does.

    A copy on this release that is not whole or holds other bytes stops the job, and nothing is deleted or replaced:
    a published file is never replaced. Another run cannot have put it there: the main runs of each publishing
    workflow are serialised (their concurrency groups), and the two workflows publish different packages. So it is a
    broken upload, and a person decides."""
    listing = releases(gh)
    here = next((a for r in listing if r["tag"] == tag for a in r["assets"] if a["name"] == name), None)
    if here is None:
        return "elsewhere" if any(a["name"] == name for r in listing for a in r["assets"]) else None
    want = {"state": "uploaded", "size": path.stat().st_size, "digest": _sha256(path)}
    got = {k: here.get(k) for k in want}
    if got != want:
        raise NotThisFile(
            f"release {tag} carries an asset {name} that is not this build's file: expected "
            f"state {want['state']}, {want['size']} bytes, {want['digest']}; found state {got['state']}, "
            f"{got['size']} bytes, {got['digest']}. Nothing was deleted or replaced. Look at {name} on the release "
            f"{tag}: if it is a broken or partial upload, delete that asset by hand and run this job again."
        )
    return "here"


def publish(debs, version, commit, gh=gh, sleep=time.sleep):
    """Upload what no release has yet to `build-<version>`. Returns the names this build's release keeps."""
    tag = f"build-{version}"
    files = named(debs)
    listing = releases(gh)
    stop_if_not_whole(listing, files, tag)  # before anything: a broken copy of one of these is for a person (#551)
    have = {a["name"] for r in listing for a in r["assets"]}
    new = {name: path for name, path in files.items() if name not in have}
    for name in sorted(files.keys() - new.keys()):
        print(f"already published: {name}")
    if not new:
        print(f"nothing new for {tag}")
        return []
    ensure_release(tag, version, commit, gh, sleep)
    kept = []
    with tempfile.TemporaryDirectory() as tmp:
        for name, path in sorted(new.items()):
            listing = releases(gh)
            stop_if_not_whole(listing, [name], tag)
            if any(a["name"] == name for r in listing for a in r["assets"]):  # another run got there first
                print(f"published meanwhile by another run: {name}")
                continue
            upload = pathlib.Path(tmp) / name  # under the stored name, so GitHub renames nothing
            shutil.copyfile(path, upload)
            # Never --clobber: a published file is never replaced.
            uploaded, found = _repeat(
                f"uploading {name} to {tag}",
                lambda upload=upload: gh("release", "upload", tag, str(upload)),
                lambda name=name, upload=upload: _where(name, tag, upload, gh),
                sleep,
            )
            if found == "elsewhere":
                print(f"published meanwhile by another run: {name}")
                continue
            print(
                f"uploaded {name} to {tag}" if uploaded else f"{name} is on {tag}, whole: the refused upload stored it"
            )
            listing = releases(gh)
            stop_if_not_whole(listing, [name], tag)  # never give up a whole copy for one that is not
            on = [r["tag"] for r in listing if any(a["name"] == name for a in r["assets"])]
            if not on:
                raise ReleaseError(f"{name} was uploaded to {tag}, but no release lists it")
            oldest = on[0]
            if oldest != tag:  # another run put it on an older release in the meantime: keep that one
                _repeat(
                    f"deleting {name} from {tag}",
                    lambda name=name: gh("release", "delete-asset", tag, name, "--yes"),
                    lambda name=name: tag not in carriers(name, gh),
                    sleep,
                )
                print(f"{name} is also on {oldest}: deleted the copy on {tag}")
                continue
            kept.append(name)
    return kept


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("debs", nargs="+", type=pathlib.Path)
    args = parser.parse_args(argv)
    try:
        publish(args.debs, repo_version(), head_commit())
    except ReleaseError as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()
