"""scripts/apt_install.py: an apt update failure is excused only when it is an outside source alone (issue #479).

The runner files are in tests/data/runner_apt/ (its README says where each came from). Samples marked "constructed"
are made from those real lines, changed as each test says.
"""

import importlib.util
import os
import pathlib
import re
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
WORKFLOWS = REPO / ".github" / "workflows"
RUNNER = REPO / "tests" / "data" / "runner_apt"
_spec = importlib.util.spec_from_file_location("apt_install", REPO / "scripts" / "apt_install.py")
apt_install = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(apt_install)

OUTPUT = (RUNNER / "apt-get-update-microsoft-unreachable.txt").read_text()
TARGETS = sorted({tuple(line.split()[:2]) for line in (RUNNER / "indextargets.txt").read_text().splitlines()})
MIRRORS = apt_install.mirror_hosts(
    {site for site, _ in TARGETS}, read=lambda path: (RUNNER / pathlib.Path(path).name).read_text()
)
MICROSOFT = "https://packages.microsoft.com/ubuntu/26.04/prod"


def _excuse(output, targets=TARGETS, mirrors=MIRRORS):
    return apt_install.excuse(output, targets, mirrors)


def test_the_runner_reaches_the_archive_through_its_mirror_list():
    uris = re.findall(r"^URIs: (\S+)$", (RUNNER / "ubuntu.sources").read_text(), re.MULTILINE)
    assert uris == ["mirror+file:/etc/apt/apt-mirrors.txt"] * 2
    assert {"azure.archive.ubuntu.com", "archive.ubuntu.com", "security.ubuntu.com"} == MIRRORS


def test_the_real_microsoft_outage_of_25_dec_is_excused():
    assert _excuse(OUTPUT) == (True, [MICROSOFT], "")


@pytest.mark.parametrize("summary", sorted(apt_install.SUMMARY_LINES))
def test_apts_summary_of_failed_downloads_is_allowed(summary):
    ok, _, reason = _excuse(OUTPUT + summary + "\n")
    assert ok, reason


def test_a_flat_source_that_answers_404_is_excused():
    """Real apt 3.0.4 output (Debian 13, not a runner; README): the proof job's kind of source, with apt's summary
    printed as E:, beside a mirror+file: source of deb.debian.org that was refreshed."""
    output = (REPO / "tests" / "data" / "apt-3.0.4-debian13-flat-source-404.txt").read_text()
    targets = [("mirror+file:/srv/apt-proof/mirrors.txt", "trixie-updates")]
    assert "E: " + apt_install.SUMMARY in output
    ok, failed, reason = apt_install.excuse(output, targets, {"deb.debian.org"})
    assert (ok, reason) == (True, "")
    assert failed == ["http://127.0.0.1:45015/nothing"]


def test_a_message_naming_a_url_that_merely_starts_like_the_failed_source_is_not_excused():
    """Constructed (the reviewer's case): an outside source at a bare host, and a message naming an archive host
    whose name starts with it."""
    output = OUTPUT.replace(MICROSOFT, "http://foo") + (
        "E: Release file for http://foo.archive.ubuntu.com/ubuntu/dists/resolute/InRelease is expired\n"
    )
    assert not _excuse(output)[0]


def test_an_outside_host_and_port_in_a_message_is_still_excused():
    """Constructed: the real Err:23 detail's 'packages.microsoft.com:443' in a W: line about that source."""
    line = f"W: Failed to fetch {MICROSOFT}/dists/resolute/Release  Cannot initiate the connection to "
    output = OUTPUT + line + "packages.microsoft.com:443 (2620:1ec:bdf::69).\n"
    ok, _, reason = _excuse(output)
    assert ok, reason


def test_a_message_about_the_failed_source_that_names_an_archive_host_is_not_excused():
    """Constructed: a W: line naming the failed source's URL and, in its text, the archive's mirror host."""
    output = OUTPUT + f"W: Failed to fetch {MICROSOFT}/dists/resolute/Release  via azure.archive.ubuntu.com:80\n"
    assert not _excuse(output)[0]


def test_an_archive_mirror_that_fails_is_not_excused():
    """Constructed: the real Get:5 line for resolute-security made an Err, with the real Err:23 detail line's form."""
    output = OUTPUT.replace(
        "Get:5 http://azure.archive.ubuntu.com/ubuntu resolute-security InRelease [137 kB]",
        "Err:5 http://azure.archive.ubuntu.com/ubuntu resolute-security InRelease\n"
        "  Cannot initiate the connection to azure.archive.ubuntu.com:80 (2603:1030::1). - connect (101: "
        "Network is unreachable)",
    )
    assert output != OUTPUT
    ok, _, reason = _excuse(output)
    assert not ok
    assert "archive or its mirrors failed" in reason


def test_a_failure_named_by_the_mirror_list_itself_is_not_excused():
    """Constructed: an Err line naming the mirror-list site, as the real Get:1 line names it."""
    output = OUTPUT.replace(
        "Get:1 file:/etc/apt/apt-mirrors.txt Mirrorlist [144 B]",
        "Err:1 mirror+file:/etc/apt/apt-mirrors.txt resolute InRelease",
    )
    assert output != OUTPUT
    assert not _excuse(output)[0]


def test_a_mirror_host_that_is_not_ubuntus_is_still_not_excused():
    """Constructed: if the image's mirror list named a host of another name, a failure there is the archive's."""
    output = OUTPUT.replace(MICROSOFT, "http://mirror.example.net/ubuntu")
    assert not _excuse(output, mirrors=MIRRORS | {"mirror.example.net"})[0]
    assert _excuse(output)[0]  # the same lines, without that host in the mirror list, are an outside source


def test_an_archive_release_with_no_hit_or_get_line_was_not_refreshed():
    """Constructed: the real output without its Get:4 line for resolute-backports' InRelease."""
    output = OUTPUT.replace("Get:4 http://azure.archive.ubuntu.com/ubuntu resolute-backports InRelease [137 kB]\n", "")
    assert output != OUTPUT
    ok, _, reason = _excuse(output)
    assert not ok
    assert "resolute-backports was not refreshed" in reason


@pytest.mark.parametrize(
    "extra",
    [
        "E: Something else went wrong",
        "W: GPG error: http://azure.archive.ubuntu.com/ubuntu resolute InRelease: The following signatures were bad",
        "E: The repository 'https://example.org/other stable Release' does not have a Release file.",
        "Something apt has never printed",
        "  an indented line after no Err line",
    ],
)
def test_a_line_it_cannot_attribute_to_the_failed_outside_source_fails_as_before(extra):
    output = OUTPUT.replace("Reading package lists...\n", "Reading package lists...\n" + extra + "\n")
    assert output != OUTPUT
    assert not _excuse(output)[0]


def test_a_failed_update_with_no_failed_fetch_is_not_excused():
    """Constructed: the real output without its Err and E lines, and a lock error instead."""
    kept = [line for line in OUTPUT.splitlines() if not line.startswith(("Err:", "  ", "E: "))]
    ok, _, reason = _excuse("\n".join(kept) + "\nE: Could not get lock /var/lib/apt/lists/lock\n")
    assert not ok
    assert "cannot attribute" in reason or "does not name only" in reason


def test_no_archive_release_listed_is_not_excused():
    ok, _, reason = _excuse(OUTPUT, targets=[(MICROSOFT, "resolute")])
    assert not ok
    assert "lists no release of Ubuntu's archive" in reason


@pytest.mark.parametrize(
    ("name", "archive"),
    [
        ("archive.ubuntu.com", True),
        ("azure.archive.ubuntu.com", True),
        ("security.ubuntu.com", True),
        ("ports.ubuntu.com", True),
        ("archive.ubuntu.com.example.net", False),
        ("notarchive.ubuntu.com", False),
        ("packages.microsoft.com", False),
        ("esm.ubuntu.com", False),
    ],
)
def test_only_ubuntus_archive_hosts_count(name, archive):
    assert apt_install.is_archive_host(name) is archive


def test_no_build_step_on_a_runner_calls_apt_get_update_itself():
    """A runner step installs through scripts/apt_install.py. Container jobs (no sudo) are left as they are: their
    apt sources come from a pinned image, not from the runner's."""
    offenders = []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for n, line in enumerate(path.read_text().splitlines(), 1):
            if re.search(r"\bsudo\s+apt(-get)?\s+(update|install)\b", line):
                offenders.append(f"{path.name}:{n}: {line.strip()}")
    assert not offenders, "\n".join(offenders)


# A fake `sudo` (runs its arguments) and `apt-get`: "update" prints $FAKE_APT_OUTPUT and exits $FAKE_APT_STATUS,
# "indextargets" prints the runner's list with its mirror list at $FAKE_APT_MIRRORS, "install" records its packages.
FAKE_SUDO = '#!/usr/bin/env bash\nexec "$@"\n'
FAKE_APT = """#!/usr/bin/env bash
case "$1" in
  update) cat "$FAKE_APT_OUTPUT"; exit "$FAKE_APT_STATUS" ;;
  indextargets) sed "s#mirror+file:/etc/apt/apt-mirrors.txt#mirror+file:$FAKE_APT_MIRRORS#" "$FAKE_APT_TARGETS" ;;
  install) shift; echo "$*" >> "$FAKE_APT_INSTALLED" ;;
  *) exit 99 ;;
esac
"""


def _main(tmp_path, output, status):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, text in (("sudo", FAKE_SUDO), ("apt-get", FAKE_APT)):
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    (tmp_path / "output").write_text(output)
    env = dict(
        os.environ,
        PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        FAKE_APT_OUTPUT=str(tmp_path / "output"),
        FAKE_APT_STATUS=str(status),
        FAKE_APT_TARGETS=str(RUNNER / "indextargets.txt"),
        FAKE_APT_MIRRORS=str(RUNNER / "apt-mirrors.txt"),
        FAKE_APT_INSTALLED=str(tmp_path / "installed"),
    )
    proc = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "apt_install.py"), "yosys", "fpga-icestorm"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    installed = (tmp_path / "installed").read_text() if (tmp_path / "installed").exists() else ""
    return proc, installed


def test_a_good_update_installs_the_packages_in_order(tmp_path):
    proc, installed = _main(tmp_path, "Hit:1 http://azure.archive.ubuntu.com/ubuntu resolute InRelease\n", 0)
    assert proc.returncode == 0, proc.stderr
    assert installed == "-y yosys fpga-icestorm\n"
    assert "::warning" not in proc.stdout


def test_the_real_outside_outage_warns_and_installs(tmp_path):
    proc, installed = _main(tmp_path, OUTPUT, 100)
    assert proc.returncode == 0, proc.stderr
    assert installed == "-y yosys fpga-icestorm\n"
    warning = "::warning title=apt source we install nothing from failed (issue #479)::"
    assert f"{warning}apt-get update failed only on {MICROSOFT};" in proc.stdout
    assert "Err:23 https://packages.microsoft.com" in proc.stdout  # apt's own output is kept in the log


def test_an_archive_outage_fails_without_installing(tmp_path):
    output = OUTPUT.replace(
        "Get:5 http://azure.archive.ubuntu.com/ubuntu resolute-security InRelease [137 kB]",
        "Err:5 http://azure.archive.ubuntu.com/ubuntu resolute-security InRelease",
    )
    proc, installed = _main(tmp_path, output, 100)
    assert proc.returncode != 0
    assert installed == ""
    assert "not only on outside sources" in proc.stderr


def test_another_exit_status_fails_without_installing(tmp_path):
    proc, installed = _main(tmp_path, OUTPUT, 1)
    assert proc.returncode != 0
    assert installed == ""
