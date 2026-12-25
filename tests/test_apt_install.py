"""scripts/apt_install.py: only Ubuntu's archive sources are refreshed; a mixed or missing one stops (issue #479)."""

import importlib.util
import pathlib
import re

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
WORKFLOWS = REPO / ".github" / "workflows"
_spec = importlib.util.spec_from_file_location("apt_install", REPO / "scripts" / "apt_install.py")
apt_install = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(apt_install)

# The layout of GitHub's Ubuntu runners: the archive in deb822 form, and the image's own third-party sources.
UBUNTU_SOURCES = """Types: deb
URIs: http://azure.archive.ubuntu.com/ubuntu/
Suites: resolute resolute-updates resolute-backports
Components: main universe restricted multiverse
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg

Types: deb
# security updates
URIs: http://security.ubuntu.com/ubuntu/
Suites: resolute-security
Components: main universe restricted multiverse
"""
MICROSOFT_LIST = "deb [arch=amd64,armhf,arm64] https://packages.microsoft.com/ubuntu/26.04/prod resolute main\n"


def _etc(tmp_path, files):
    etc = tmp_path / "apt"
    (etc / "sources.list.d").mkdir(parents=True)
    for name, text in files.items():
        (etc / name).write_text(text)
    return etc


def test_the_runner_layout_refreshes_the_archive_and_leaves_the_image_sources(tmp_path):
    etc = _etc(
        tmp_path,
        {
            "sources.list": "# Ubuntu sources have moved to /etc/apt/sources.list.d/ubuntu.sources\n",
            "sources.list.d/ubuntu.sources": UBUNTU_SOURCES,
            "sources.list.d/microsoft-prod.list": MICROSOFT_LIST,
        },
    )
    ours, others = apt_install.archive_files(etc)
    assert ours == [etc / "sources.list.d" / "ubuntu.sources"]
    assert others == [etc / "sources.list.d" / "microsoft-prod.list"]


def test_a_one_line_sources_list_of_the_archive_is_ours(tmp_path):
    etc = _etc(
        tmp_path,
        {
            "sources.list": "deb http://archive.ubuntu.com/ubuntu noble main\n"
            "deb-src [trusted=yes] http://au.archive.ubuntu.com/ubuntu noble main\n"
            "# deb https://example.com/not-a-source noble main\n"
        },
    )
    assert apt_install.archive_files(etc) == ([etc / "sources.list"], [])


def test_a_file_that_mixes_the_archive_with_another_source_stops(tmp_path):
    etc = _etc(tmp_path, {"sources.list": "deb http://archive.ubuntu.com/ubuntu noble main\n" + MICROSOFT_LIST})
    with pytest.raises(SystemExit, match="mixes Ubuntu's archive with other sources"):
        apt_install.archive_files(etc)


def test_no_archive_source_stops(tmp_path):
    etc = _etc(tmp_path, {"sources.list.d/microsoft-prod.list": MICROSOFT_LIST})
    with pytest.raises(SystemExit, match=r"no apt source file .* is Ubuntu's archive"):
        apt_install.archive_files(etc)


@pytest.mark.parametrize(
    ("uri", "archive"),
    [
        ("http://archive.ubuntu.com/ubuntu/", True),
        ("http://azure.archive.ubuntu.com/ubuntu/", True),
        ("https://security.ubuntu.com/ubuntu", True),
        ("http://ports.ubuntu.com/ubuntu-ports/", True),
        ("http://archive.ubuntu.com.example.net/ubuntu/", False),
        ("http://notarchive.ubuntu.com/ubuntu/", False),
        ("https://packages.microsoft.com/ubuntu/26.04/prod", False),
        ("http://ppa.launchpadcontent.net/x/y/ubuntu", False),
    ],
)
def test_only_ubuntus_archive_hosts_count(uri, archive):
    assert apt_install.is_archive(uri) is archive


def test_no_build_step_on_a_runner_refreshes_every_apt_source():
    """A runner step installs through scripts/apt_install.py. Container jobs (no sudo) are left as they are: their
    apt sources come from a pinned image, not from the runner's."""
    offenders = []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for n, line in enumerate(path.read_text().splitlines(), 1):
            if re.search(r"\bsudo\s+apt(-get)?\s+(update|install)\b", line):
                offenders.append(f"{path.name}:{n}: {line.strip()}")
    assert not offenders, "\n".join(offenders)
