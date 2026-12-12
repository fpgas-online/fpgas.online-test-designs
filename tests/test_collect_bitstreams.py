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


def test_a_workflow_that_uploads_a_bitstream_is_named_as_a_build():
    """Its name is how the bundle finds it."""
    uploads = {}
    for path in sorted(WORKFLOWS.glob("*.yml")):
        if path.name == "collect-bitstreams.yml":
            continue
        for step in _steps(path):
            is_upload = step.get("uses", "").startswith("actions/upload-artifact")
            if is_upload and re.search(r"\.(bit|bin|uf2|dfu)\b|gateware", str(step["with"]["path"])):
                uploads[path.name] = yaml.safe_load(path.read_text())["name"]
    assert len(uploads) >= 9, uploads
    assert [name for name, title in uploads.items() if not title.startswith("Build: ")] == []
