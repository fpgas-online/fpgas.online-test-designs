"""CI updates the package lists without Microsoft's server, which is in the runner's image and no job needs (#400).

They fail if a job on GitHub's own image runs a plain `apt-get update`, if .github/apt-update.sh leaves that server in,
takes out anything else, or hides a failing update.
"""

import os
import pathlib
import re
import subprocess

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ".github/apt-update.sh"
MICROSOFT = {
    "microsoft-prod.list": "deb [arch=amd64] https://packages.microsoft.com/ubuntu/24.04/prod noble main\n",
    "microsoft-prod.sources": "Types: deb\nURIs: https://packages.microsoft.com/ubuntu/26.04/prod\nSuites: resolute\n",
}


def test_every_job_on_the_runners_image_uses_the_script():
    using = 0
    for path in sorted((REPO / ".github/workflows").glob("*.yml")):
        for name, job in yaml.safe_load(path.read_text())["jobs"].items():
            for step in job.get("steps", []):
                run = str(step.get("run", ""))
                using += SCRIPT in run
                if not job.get("container"):  # a container has its own sources
                    assert not re.search(r"\bapt(-get)?\b[^\n;&|]* update\b", run), f"{path.name}, {name}: use {SCRIPT}"
    assert using


@pytest.fixture
def update(tmp_path):
    """Run the script on a folder of sources, with a `sudo` that runs its command and an `apt-get` that exits `rc`."""

    def go(sources, rc=0):
        folder, commands = tmp_path / "sources.list.d", tmp_path / "bin"
        folder.mkdir()
        commands.mkdir()
        for name, text in sources.items():
            (folder / name).write_text(text)
        (commands / "sudo").write_text('#!/bin/sh\nexec "$@"\n')
        (commands / "apt-get").write_text(f'#!/bin/sh\necho "apt-get $*: $(ls {folder} | xargs)"\nexit {rc}\n')
        for command in commands.iterdir():
            command.chmod(0o755)
        env = {**os.environ, "PATH": f"{commands}:{os.environ['PATH']}", "APT_SOURCES": str(folder)}
        return subprocess.run([REPO / SCRIPT], env=env, text=True, capture_output=True)

    return go


@pytest.mark.parametrize("name", MICROSOFT)
def test_only_microsofts_source_goes_and_before_the_update(update, name):
    ubuntu = {"ubuntu.sources": "Types: deb\nURIs: http://archive.ubuntu.com/ubuntu\n"}
    r = update({**ubuntu, name: MICROSOFT[name]})
    assert r.returncode == 0 and r.stdout.splitlines()[-1] == "apt-get update: ubuntu.sources", r.stdout + r.stderr


def test_an_image_without_it_is_fine(update):
    r = update({})
    assert r.returncode == 0 and r.stdout == "apt-get update: \n", r.stdout + r.stderr


def test_an_update_that_fails_fails_the_step(update):
    assert update(MICROSOFT, rc=100).returncode == 100
