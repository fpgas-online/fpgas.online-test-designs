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
It calls the GitHub API through `gh`, with the job's GH_TOKEN. Standard library only.
"""

import argparse
import importlib.util
import json
import pathlib
import subprocess
import sys
import tempfile
import time

REPO = pathlib.Path(__file__).resolve().parents[1]
WORKFLOW = "build-uart-test.yml"
ARTIFACT = "uart-test-arty"
POLL_SECONDS = 60

_spec = importlib.util.spec_from_file_location("compare_builds", REPO / "scripts" / "compare_builds.py")
compare_builds = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(compare_builds)


class Refused(Exception):
    pass


def gh_json(path):
    out = subprocess.run(["gh", "api", path], check=True, capture_output=True, text=True).stdout
    return json.loads(out)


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
            argv = ["gh", "run", "download", str(run["id"]), "--repo", args.repo, "-n", ARTIFACT, "-D", where]
            subprocess.run(argv, check=True)
            bits = sorted(pathlib.Path(where).rglob("*.bit"))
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
