"""collect-bitstreams.yml waits for, and takes bitstreams from, the "Build: " workflows and no others, except
"Build: PCIe Enumeration", whose bitstreams are in no package (see the tests at the end).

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


# A red PCIe Enumeration run on main does not stop the publish: its bitstreams are in no package (#98, #497).
NOT_WAITED_FOR = "Build: PCIe Enumeration"
PCIE = WORKFLOWS / "pcie-enumeration-build.yml"


def test_the_pcie_enumeration_workflow_is_the_one_left_out():
    assert yaml.safe_load(PCIE.read_text())["name"] == NOT_WAITED_FOR


def test_every_selection_of_build_runs_or_workflows_leaves_the_pcie_build_out_by_name():
    selections = re.findall(r'select\([^\n]*\(\.name \| startswith\("Build: "\)\)[^\n]*', COLLECT)
    assert len(selections) == 4  # the two waits, the download, and a pull request's fallback to main's builds
    assert all(f'(.name | startswith("Build: ")) and .name != "{NOT_WAITED_FOR}"' in s for s in selections)


def _check_regexp():
    (pattern,) = re.findall(r'check-regexp: "([^"]+)"', COLLECT)
    return re.compile(pattern)


def test_the_check_name_wait_matches_no_pcie_enumeration_job():
    jobs = yaml.safe_load(PCIE.read_text())["jobs"].values()
    assert [job["name"] for job in jobs if _check_regexp().search(job["name"])] == []


def test_the_check_name_wait_still_matches_every_job_of_the_other_builds_that_builds_a_bitstream():
    """Every job of the other "Build: " workflows that uploads an artifact is one the wait matches, so each still
    gates; renaming any one of them out of the pattern would fail here."""
    ungated = []
    for path in WORKFLOWS.glob("*.yml"):
        workflow = yaml.safe_load(path.read_text())
        if not workflow["name"].startswith("Build: ") or workflow["name"] == NOT_WAITED_FOR:
            continue
        for key, job in workflow["jobs"].items():
            uploads = any(step.get("uses", "").startswith("actions/upload-artifact") for step in job.get("steps", []))
            if uploads and not _check_regexp().search(job.get("name", key)):
                ungated.append(f"{workflow['name']}: {job.get('name', key)}")
    assert ungated == []


def test_the_start_check_and_the_wait_use_the_same_job_names():
    """The first step counts board checks with the same pattern, so a PCIe-only change waits for nothing."""
    assert f'select(test("{_check_regexp().pattern}"))' in COLLECT
