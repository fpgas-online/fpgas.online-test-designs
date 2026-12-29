#!/usr/bin/env python3
"""Check that designs/README.md's build made the bitstream CI ships (issue #488).

    python3 scripts/check_documented_build.py --repo OWNER/NAME --sha SHA --event EVENT BITSTREAM

.github/workflows/documented-path.yml runs the README's "Building" commands on a fresh runner, then this. It takes
the Arty A7-35T UART bitstream that "Build: UART Test" (build-uart-test.yml, artifact `uart-test-arty`) made, and
compares the two bitstreams' configuration data: everything from the sync word on. The header before it holds the
build's time, so it differs between any two builds (scripts/compare_builds.py says why).

Which run of "Build: UART Test" it takes:

- its newest run for this commit, waited for until it finishes, polling once a minute (the step's timeout bounds
  the wait);
- when it has no run for this commit (a pull request it did not build: nothing it is built from changed; or a
  workflow_dispatch), main's newest successful push run, chosen from the plain list of its newest runs as Collect
  Bitstreams chooses it (#133, #144), and named in a notice. A pull request's checkout is main as it is now with the
  pull request merged: if a newer main changed the Arty UART test's sources and its build has not finished, the
  data differ and the check fails; a warning says so, and a re-run after main's build passes.

It fails, saying why, when that run is not found, made no `uart-test-arty`, the artifact has expired, or the
configuration data differ.
It calls the GitHub API through `gh`, with the job's GH_TOKEN. A refused request does not stop it (#546, #549): each
read goes through scripts/gh_api_retry.sh, and the download is tried again into a new, empty directory, up to
GH_API_ATTEMPTS times GH_API_PAUSE s apart, then it fails loudly. Standard library only.
"""

import argparse
import importlib.util
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import time

REPO = pathlib.Path(__file__).resolve().parents[1]
RETRY = REPO / "scripts" / "gh_api_retry.sh"
WORKFLOW = "build-uart-test.yml"
ARTIFACT = "uart-test-arty"
POLL_SECONDS = 60

_spec = importlib.util.spec_from_file_location("compare_builds", REPO / "scripts" / "compare_builds.py")
compare_builds = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(compare_builds)


class Refused(Exception):
    pass


def gh_json(path):
    """One read, through scripts/gh_api_retry.sh. Its messages (a retry, the ::error after the last) reach the log."""
    run = subprocess.run(["bash", str(RETRY), path], stdout=subprocess.PIPE, text=True)
    if run.returncode:
        raise Refused(f"gh api {path} failed (exit {run.returncode}): see the ::error above")
    return json.loads(run.stdout)


def _settings():
    """GH_API_ATTEMPTS and GH_API_PAUSE, read and refused as scripts/gh_api_retry.sh reads and refuses them."""
    attempts, pause = os.environ.get("GH_API_ATTEMPTS", "4"), os.environ.get("GH_API_PAUSE", "15")
    if not re.fullmatch(r"[1-9][0-9]*", attempts):
        raise Refused(f"GH_API_ATTEMPTS must be a whole number above 0 with no leading 0, not {attempts!r}")
    if not re.fullmatch(r"0|[1-9][0-9]*", pause):
        raise Refused(f"GH_API_PAUSE must be a whole number of seconds with no leading 0, not {pause!r}")
    return int(attempts), int(pause)


def download_reference(run_id, repo, where, run=None, sleep=time.sleep):
    """`gh run download` of the reference artifact into a new, empty directory under `where`, which it returns. A
    refused download may leave part of a file behind, and gh's help does not say what it does with files already
    there, so each attempt starts in a directory of its own."""
    run = run or subprocess.run
    attempts, pause = _settings()
    for n in range(1, attempts + 1):
        dest = pathlib.Path(where) / f"attempt-{n}"
        dest.mkdir()
        rc = run(["gh", "run", "download", str(run_id), "--repo", repo, "-n", ARTIFACT, "-D", str(dest)]).returncode
        if rc == 0:
            return dest
        if n < attempts:
            print(f"gh run download of {ARTIFACT} from run {run_id}: attempt {n} of {attempts} failed (exit {rc}); "
                  f"trying again in {pause} s", file=sys.stderr, flush=True)  # fmt: skip
            sleep(pause)
    print(f"::error title=gh run download failed {attempts} times::{ARTIFACT} from run {run_id} failed on all "
          f"{attempts} attempts, {pause} s apart; the last exit status was {rc}")  # fmt: skip
    raise Refused(f"gh run download of {ARTIFACT} from run {run_id} failed on all {attempts} attempts")


def runs_of_commit(runs, sha):
    """This commit's runs, newest first."""
    return sorted((r for r in runs if r["head_sha"] == sha), key=lambda r: r["id"], reverse=True)


def mains_newest_success(runs):
    """Main's newest push run that succeeded, from the plain list (newest first, as GitHub gives it).

    Returns (run, how many newer main pushes were passed over). Raises Refused when main has push runs but none
    of them succeeded, or has none at all."""
    mains = [r for r in runs if r["head_branch"] == "main" and r["event"] == "push"]
    if not mains:
        raise Refused(f"none of the {len(runs)} newest runs of {WORKFLOW} is a push to main")
    for skipped, r in enumerate(mains):
        if r["status"] == "completed" and r["conclusion"] == "success":
            return r, skipped
    raise Refused(f"none of main's newest runs of {WORKFLOW} succeeded")


def choose_run(repo, sha, event, wait=True, get=gh_json, sleep=time.sleep):
    runs_path = f"repos/{repo}/actions/workflows/{WORKFLOW}/runs"
    while True:
        runs = get(f"{runs_path}?head_sha={sha}&per_page=100")["workflow_runs"]
        mine = runs_of_commit(runs, sha)
        if not mine:
            break
        run = mine[0]
        if run["status"] == "completed":
            print(f"Build: UART Test run {run['id']} for {sha}: {run['conclusion']}", flush=True)
            return run
        if not wait:
            raise Refused(f"run {run['id']} for {sha} is {run['status']}")
        print(f"Build: UART Test run {run['id']} for {sha} is {run['status']}; waiting", flush=True)
        sleep(POLL_SECONDS)
    if event == "push":
        raise Refused(f"{WORKFLOW} has no run for {sha}, and on a push to main it always runs")
    # A pull request it did not build (paths filter), or a workflow_dispatch: main's newest successful build. Not
    # filtered in the query: see mains_newest_success.
    run, skipped = mains_newest_success(get(f"{runs_path}?per_page=100")["workflow_runs"])
    print(
        f"::notice::Build: UART Test has no run for {sha} ({event}): the reference is main's run {run['id']} "
        f"at {run['head_sha']}"
    )
    if skipped:
        # The checkout may hold a newer main than that run built; if that main changed what the Arty UART test is
        # built from, the data differ and this check fails. Re-run it when main's build has finished.
        print(
            f"::warning::{skipped} newer run(s) of {WORKFLOW} on main are not finished or did not succeed: "
            "if this check fails, re-run it after they finish"
        )
    return run


def same_configuration_data(ours, theirs):
    a = compare_builds._bitstream_data_sha256(pathlib.Path(ours))
    b = compare_builds._bitstream_data_sha256(pathlib.Path(theirs))
    print(f"configuration data sha256: documented build {a}, Build: UART Test {b}")
    return a == b


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--event", required=True)
    parser.add_argument("bitstream")
    args = parser.parse_args(argv)
    try:
        run = choose_run(args.repo, args.sha, args.event)
        artifacts = gh_json(f"repos/{args.repo}/actions/runs/{run['id']}/artifacts")["artifacts"]
        mine = [a for a in artifacts if a["name"] == ARTIFACT]
        if not mine:
            names = ", ".join(a["name"] for a in artifacts) or "none"
            raise Refused(f"run {run['id']} made no {ARTIFACT} (its artifacts: {names})")
        if all(a.get("expired") for a in mine):
            raise Refused(f"the {ARTIFACT} of run {run['id']} has expired: re-run that build")
        with tempfile.TemporaryDirectory(prefix=".reference-", dir=pathlib.Path.cwd()) as where:
            bits = sorted(download_reference(run["id"], args.repo, where).rglob("*.bit"))
            if len(bits) != 1:
                raise Refused(f"{ARTIFACT} of run {run['id']} holds {len(bits)} .bit files, not one")
            same = same_configuration_data(args.bitstream, bits[0])
    except (Refused, compare_builds.Incomplete) as e:
        sys.exit(f"check_documented_build.py: {e}")
    if not same:
        sys.exit("check_documented_build.py: the README's build made different configuration data from CI's")
    print("the README's build made the bitstream CI ships")


if __name__ == "__main__":
    main()
