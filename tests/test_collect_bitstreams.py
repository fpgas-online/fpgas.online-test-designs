"""collect-bitstreams.yml waits for, and takes bitstreams from, the "Build: " workflows and no others.

Waiting for the rest made a pull request that builds no bitstream fail: on 12 December 2026 the Acorn driver's jobs
were queued for an hour behind the rest of the organisation, and the wait gave up.
"""

import pathlib
import re

import yaml

WORKFLOWS = pathlib.Path(__file__).resolve().parents[1] / ".github" / "workflows"
COLLECT = (WORKFLOWS / "collect-bitstreams.yml").read_text()


def _steps(path):
    return [step for job in yaml.safe_load(path.read_text())["jobs"].values() for step in job.get("steps", [])]


def test_every_choice_among_the_commits_runs_is_of_build_workflows():
    chosen = re.findall(r"\.workflow_runs\[\] \| select\(.*", COLLECT)
    assert len(chosen) == 3  # the wait for a first build, the wait for the last, and the download
    assert all('(.name | startswith("Build: "))' in line for line in chosen)


def test_a_workflow_that_uploads_anything_is_named_as_a_build():
    """Its name is how the bundle finds it. The Acorn's driver packages are not for the bundle."""
    uploads = {
        yaml.safe_load(path.read_text())["name"]
        for path in WORKFLOWS.glob("*.yml")
        if any(step.get("uses", "").startswith("actions/upload-artifact") for step in _steps(path))
    }
    others = {name for name in uploads if not name.startswith("Build: ")}
    assert others == {"Collect Bitstreams", "Acorn LitePCIe debs"} and len(uploads) > len(others)


def test_the_wait_ends_without_a_build_only_once_lints_run_exists():
    """Lint runs on every pull request, so its run says that GitHub has made this commit's runs."""
    lint = yaml.safe_load((WORKFLOWS / "lint.yml").read_text())
    trigger = lint[True]["pull_request"]  # YAML 1.1 reads the key `on` as true
    assert lint["name"] == "Lint" and not (trigger or {}).get("paths") and not (trigger or {}).get("paths-ignore")
    assert 'if any(.workflow_runs[]; .name == "Lint") then' in COLLECT
