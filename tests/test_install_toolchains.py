"""One install for CI and for `make setup`, and a workflow that runs the README's build as written (issue #488).

- Every CI build job installs its toolchains with scripts/install_toolchains.py, and `make install-toolchains`
  runs the same script with every kind.
- `make install-litex` runs CI's "Install Python dependencies" command.
- .github/workflows/documented-path.yml runs designs/README.md's "Building" block exactly, and
  scripts/check_documented_build.py compares its bitstream with the one "Build: UART Test" made.
"""

import importlib.util
import io
import os
import pathlib
import re
import subprocess

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[1]
WORKFLOWS = REPO / ".github" / "workflows"
ACTION = "./.github/actions/install-toolchains"
ACTION_FILE = REPO / ".github" / "actions" / "install-toolchains" / "action.yml"
INSTALL = 'python3 "$GITHUB_WORKSPACE/scripts/install_toolchains.py"'
# What a workflow that runs the action must rebuild on: the action and every script it runs (#453).
ACTION_SOURCES = {
    ".github/actions/install-toolchains/**",
    "scripts/install_toolchains.py",
    "scripts/apt_install.py",
    "scripts/apt_deb_cache.py",
}


def _load(name):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


install = _load("install_toolchains")
check = _load("check_documented_build")


def _workflows():
    return {p.name: yaml.safe_load(p.read_text()) for p in sorted(WORKFLOWS.glob("*.yml"))}


def _commands(text):
    """Shell lines with continuation joined and runs of spaces made one."""
    return [" ".join(line.split()) for line in text.replace("\\\n", " ").splitlines() if line.strip()]


def _make_recipe(target):
    """The recipe lines of a target in mk/common.mk."""
    lines = (REPO / "mk" / "common.mk").read_text().splitlines()
    start = lines.index(f"{target}:")
    recipe = []
    for line in lines[start + 1 :]:
        if not line.startswith("\t"):
            break
        recipe.append(line[1:])
    return recipe


# ---------------------------------------------------------------------------------------------------------------
# CI's install steps


def _action_steps():
    return yaml.safe_load(ACTION_FILE.read_text())["runs"]["steps"]


def test_every_toolchain_install_in_ci_is_the_one_script():
    """No job installs yosys, nextpnr, icestorm or the snap by itself: a step that names any of them is the
    install-toolchains action, with the kinds its name gives, after actions/checkout (a local action is read from the
    checkout), and the action runs the script with those kinds. pcie-enumeration-build.yml's container jobs are the
    exception: their toolchain is the pinned regymm/openxc7 image (#487)."""
    found, offenders = 0, []
    pattern = r"\bsnap\b|openxc7_|nextpnr-ice40|fpga-icestorm|apt_install\.py\"? yosys"
    for name, workflow in _workflows().items():
        for job_id, job in workflow["jobs"].items():
            checked_out = False
            for step in job.get("steps", []):
                run = step.get("run", "")
                title = step.get("name", "")
                if re.search(pattern, run):
                    offenders.append(f"{name} {job_id}: {title}")
                if str(step.get("uses", "")).startswith("actions/checkout"):
                    checked_out = True
                if step.get("uses") == ACTION and not title.startswith(("Install openXC7", "Install iCE40")):
                    offenders.append(f"{name} {job_id}: {title}: the action under another name")
                if not title.startswith(("Install openXC7", "Install iCE40")):
                    continue
                kinds = ["openxc7" if "openXC7" in title else "ice40"] + (
                    ["riscv"] if "cross compiler" in title else []
                )
                found += 1
                expected = {"name": title, "timeout-minutes": step.get("timeout-minutes"), "uses": ACTION}
                expected["with"] = {"kinds": " ".join(kinds)}
                if step != expected or not isinstance(step["timeout-minutes"], int) or not checked_out:
                    offenders.append(f"{name} {job_id}: {title}: {step} (after checkout: {checked_out})")
    assert offenders == []
    assert found >= 40  # 43 on 27 Dec 2026: a step renamed out of the check is not a pass
    # The action's own steps install nothing by name either, and its last step is the script with the input's kinds.
    steps = _action_steps()
    assert not [s for s in steps if re.search(pattern, s.get("run", ""))]
    install_step = steps[-1]
    assert install_step["run"] == f'{INSTALL} --apt-archives "$RUNNER_TEMP/apt-debs" $KINDS'
    assert install_step["env"] == {"KINDS": "${{ inputs.kinds }}"}
    assert [s for s in steps if "install_toolchains.py" in s.get("run", "")] == [install_step]


def test_every_workflow_that_runs_the_script_rebuilds_when_it_changes():
    """A workflow that runs the action rebuilds when the action or a script it runs changes; none runs the script
    itself, outside the action."""
    users = 0
    for name, workflow in _workflows().items():
        steps = [s for j in workflow["jobs"].values() for s in j.get("steps", [])]
        assert not any("scripts/install_toolchains.py" in s.get("run", "") for s in steps), name
        if any(s.get("uses") == ACTION for s in steps):
            users += 1
            assert set(workflow[True]["pull_request"]["paths"]) >= ACTION_SOURCES, name
    assert users >= 9  # 9 on 29 Dec 2026: a workflow moved off the action is not a pass
    # The action runs these two; they run (install_toolchains.py) or import (apt_deb_cache.py) apt_install.py.
    runs = " ".join(s.get("run", "") for s in _action_steps())
    assert '"$GITHUB_WORKSPACE/scripts/apt_deb_cache.py"' in runs and INSTALL in runs


def test_the_script_installs_what_ci_installed_before():
    """The four installs CI's jobs ran until #488, as apt package lists in their order."""
    assert install.apt_packages(["openxc7", "riscv"]) == [
        "yosys",
        "gcc-riscv64-unknown-elf",
        "picolibc-riscv64-unknown-elf",
    ]
    assert install.apt_packages(["openxc7"]) == ["yosys"]
    assert install.apt_packages(["ice40", "riscv"]) == [
        "yosys",
        "nextpnr-ice40",
        "fpga-icestorm",
        "gcc-riscv64-unknown-elf",
        "picolibc-riscv64-unknown-elf",
    ]
    assert install.apt_packages(["ice40"]) == ["yosys", "nextpnr-ice40", "fpga-icestorm"]
    assert install.apt_packages(["riscv", "ice40", "openxc7"]) == install.apt_packages(["openxc7", "ice40", "riscv"])


def test_openxc7_downloads_the_pinned_snap_installs_it_and_makes_the_four_aliases(monkeypatch, tmp_path):
    ran, fetched = [], []

    def urlopen(url, timeout):
        fetched.append(url)
        return io.BytesIO(b"a snap")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(install, "_run", ran.append)
    monkeypatch.setattr(install, "_sudo", lambda: ["sudo"])
    monkeypatch.setattr(install.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(install.urllib.request, "urlopen", urlopen)
    install.main(["openxc7", "riscv"])
    assert fetched == ["https://github.com/openXC7/openXC7-snap/releases/download/0.8.2/openxc7_0.8.2_amd64.snap"]
    apt, snap, *aliases = ran
    assert apt[1:] == [str(REPO / "scripts" / "apt_install.py"), "yosys", *install.APT["riscv"]]
    assert snap[:5] == ["sudo", "snap", "install", "--classic", "--dangerous"]
    assert snap[5].endswith("/openxc7_0.8.2_amd64.snap")
    assert aliases == [
        ["sudo", "snap", "alias", "openxc7.nextpnr-xilinx", "nextpnr-xilinx"],
        ["sudo", "snap", "alias", "openxc7.fasm2frames", "fasm2frames"],
        ["sudo", "snap", "alias", "openxc7.xc7frames2bit", "xc7frames2bit"],
        ["sudo", "snap", "alias", "openxc7.bbasm", "bbasm"],
    ]
    assert list(tmp_path.iterdir()) == []  # the download is removed


def test_ice40_alone_touches_no_snap(monkeypatch):
    ran = []
    monkeypatch.setattr(install, "_run", ran.append)
    monkeypatch.setattr(install.urllib.request, "urlopen", lambda url: pytest.fail("downloaded " + url))
    install.main(["ice40"])
    assert [r[2:] for r in ran] == [["yosys", "nextpnr-ice40", "fpga-icestorm"]]


@pytest.mark.parametrize("argv", [[], ["vivado"], ["openxc7", "ecp5"]])
def test_an_unknown_or_missing_kind_stops_before_installing_anything(monkeypatch, argv):
    monkeypatch.setattr(install, "_run", lambda a: pytest.fail(f"ran {a}"))
    with pytest.raises(SystemExit, match="usage"):
        install.main(argv)


def test_openxc7_without_snapd_stops_loud(monkeypatch):
    monkeypatch.setattr(install, "_run", lambda a: None)
    monkeypatch.setattr(install.shutil, "which", lambda name: None)
    with pytest.raises(SystemExit, match="snapd"):
        install.main(["openxc7"])


# ---------------------------------------------------------------------------------------------------------------
# make setup


def test_make_install_toolchains_runs_the_script_with_every_kind():
    assert _make_recipe("install-toolchains") == [
        f"python3 $(REPO_ROOT)/scripts/install_toolchains.py {' '.join(install.KINDS)}"
    ]


def test_make_install_litex_runs_cis_python_install():
    ci = {
        s["run"].strip()
        for w in _workflows().values()
        for j in w["jobs"].values()
        for s in j.get("steps", [])
        if s.get("name") == "Install Python dependencies"
    }
    install = "bash scripts/uv_sync_retry.sh --extra build"
    # The PCIe Enumeration jobs run it in the container, as the script's deps stage (#487): the stage is this command.
    container = {s for s in ci if s.startswith("bash designs/pcie-enumeration/build_in_container.sh ")}
    assert all(s.endswith(" deps") for s in container), container
    script = (REPO / "designs" / "pcie-enumeration" / "build_in_container.sh").read_text()
    assert re.search(r"^\s+deps\)\n\s+" + re.escape(install) + r"\n", script, re.MULTILINE)
    assert ci - container == {install}
    assert _make_recipe("install-litex") == ["cd $(REPO_ROOT) && " + install]


def test_make_setup_is_the_two_installs_and_puts_nothing_on_path():
    common = (REPO / "mk" / "common.mk").read_text()
    assert re.search(r"^setup: install-litex install-toolchains$", common, re.MULTILINE)
    assert "PATH" not in common.split("# Set-up targets", 1)[1].split("\n.PHONY", 1)[1]
    assert not (REPO / "scripts" / "setup_toolchains.py").exists()


def test_make_setup_runs_what_the_recipes_say():
    out = subprocess.run(["make", "-n", "setup"], cwd=REPO, capture_output=True, text=True, check=True).stdout
    lines = out.splitlines()
    assert lines[0] == f"cd {REPO} && bash scripts/uv_sync_retry.sh --extra build"
    assert lines[1] == f"python3 {REPO}/scripts/install_toolchains.py openxc7 ice40 riscv"


# ---------------------------------------------------------------------------------------------------------------
# The documented path


def _readme_block():
    readme = (REPO / "designs" / "README.md").read_text()
    section = readme.split("## Building", 1)[1].split("\n## ", 1)[0]
    return re.findall(r"```sh\n(.*?)```", section, re.DOTALL)[0]


def _documented_job():
    workflow = yaml.safe_load((WORKFLOWS / "documented-path.yml").read_text())
    return workflow, workflow["jobs"]["documented-path"]


def test_the_documented_path_workflow_runs_the_readme_block_as_written():
    _, job = _documented_job()
    (step,) = [s for s in job["steps"] if s.get("name") == 'designs/README.md "Building", as written']
    assert step["run"] == _readme_block()


def test_the_documented_path_compares_the_bitstream_the_readme_build_writes():
    _, job = _documented_job()
    (step,) = [s for s in job["steps"] if "check_documented_build.py" in s.get("run", "")]
    build = _commands(_readme_block())[1]
    variant = re.search(r"--variant (\S+)", build)[1]
    assert "uart_soc_arty.py" in build
    assert f"designs/uart/build/arty-{variant}-yosys-nextpnr/gateware/digilent_arty.bit" in step["run"]
    assert check.ARTIFACT == "uart-test-arty" and check.WORKFLOW == "build-uart-test.yml"
    uart = yaml.safe_load((WORKFLOWS / check.WORKFLOW).read_text())
    (upload,) = [s for s in uart["jobs"]["build-arty"]["steps"] if s.get("uses", "").startswith("actions/upload")]
    assert upload["with"]["name"] == check.ARTIFACT
    assert f"arty-{variant}-yosys-nextpnr/gateware/*.bit" in upload["with"]["path"]


def test_the_documented_path_runs_whenever_the_arty_uart_build_would():
    """A pull request that changes what the Arty UART test is built from runs it, so it is never compared with
    main's build of different sources; and it runs when its own commands or scripts change."""
    workflow, _ = _documented_job()
    mine = set(workflow[True]["pull_request"]["paths"])
    uart = set(yaml.safe_load((WORKFLOWS / check.WORKFLOW).read_text())[True]["pull_request"]["paths"])
    assert uart - {"tmp/**"} <= mine  # tmp/ holds diagnostic builds, which the README's build does not read
    assert {
        "designs/README.md",
        "Makefile",
        "mk/**",
        "scripts/install_toolchains.py",
        "scripts/check_documented_build.py",
        "scripts/compare_builds.py",
        ".github/workflows/documented-path.yml",
    } <= mine


def test_the_documented_path_is_not_a_build_collect_takes_from():
    """Collect takes artifacts only from "Build: " runs that succeeded, and waits on the check names its pattern
    matches: neither may include this workflow, or a red documented path would stop a publish."""
    workflow, job = _documented_job()
    assert not workflow["name"].startswith("Build: ")
    assert not any(s.get("uses", "").startswith("actions/upload-artifact") for s in job["steps"])
    collect = yaml.safe_load((WORKFLOWS / "collect-bitstreams.yml").read_text())
    (pattern,) = [
        s["with"]["check-regexp"]
        for j in collect["jobs"].values()
        for s in j.get("steps", [])
        if "check-regexp" in s.get("with", {})
    ]
    assert not re.match(pattern, job["name"])


def test_the_readme_names_what_the_script_installs():
    readme = (REPO / "designs" / "README.md").read_text()
    bullet = " ".join(readme.split("- **`make setup`**", 1)[1].split("\n- **", 1)[0].split())
    for package in install.apt_packages(install.KINDS):
        assert f"`{package}`" in bullet, package
    assert f"version {install.OPENXC7_VERSION}" in bullet
    for alias in install.OPENXC7_ALIASES:
        assert f"`{alias}`" in bullet, alias


def test_a_dropped_download_is_tried_again_and_the_last_failure_stops_it(tmp_path, monkeypatch):
    tries, slept = [], []

    def urlopen(url, timeout):
        tries.append(timeout)
        if len(tries) == 1:
            raise TimeoutError("stalled")
        if len(tries) == 2:
            raise install.http.client.IncompleteRead(b"half a snap")
        return io.BytesIO(b"snap")

    monkeypatch.setattr(install.urllib.request, "urlopen", urlopen)
    install.download("https://example.invalid/s.snap", tmp_path / "s.snap", attempts=3, sleep=slept.append)
    assert (tmp_path / "s.snap").read_bytes() == b"snap" and tries == [install.READ_TIMEOUT] * 3 and len(slept) == 2
    tries.clear()
    monkeypatch.setattr(install.urllib.request, "urlopen", lambda url, timeout: (_ for _ in ()).throw(OSError("reset")))
    with pytest.raises(OSError, match="reset"):
        install.download("https://example.invalid/s.snap", tmp_path / "t.snap", attempts=2, sleep=slept.append)


# check_documented_build.py


def _run(id, sha, status="completed", conclusion="success", branch="main", event="push"):
    return {
        "id": id,
        "head_sha": sha,
        "status": status,
        "conclusion": conclusion,
        "head_branch": branch,
        "event": event,
    }


def test_it_waits_for_this_commits_run_to_finish():
    answers = iter(
        [
            {"workflow_runs": [_run(7, "abc", status="in_progress", conclusion=None, event="pull_request")]},
            {"workflow_runs": [_run(7, "abc", event="pull_request")]},
        ]
    )
    slept = []
    run = check.choose_run("o/r", "abc", "pull_request", get=lambda path: next(answers), sleep=slept.append)
    assert run["id"] == 7 and slept == [check.POLL_SECONDS]


def test_it_takes_the_newest_run_of_this_commit():
    runs = [_run(5, "abc"), _run(9, "abc"), _run(11, "zzz")]
    assert check.choose_run("o/r", "abc", "push", get=lambda p: {"workflow_runs": runs})["id"] == 9


def test_a_pull_request_it_did_not_build_takes_mains_newest_success(capsys):
    runs = [
        _run(30, "new", status="in_progress", conclusion=None),
        _run(29, "pr2", branch="feature", event="pull_request"),
        _run(28, "bad", conclusion="failure"),
        _run(27, "good"),
    ]
    run = check.choose_run("o/r", "abc", "pull_request", get=lambda p: {"workflow_runs": runs})
    assert run["id"] == 27
    out = capsys.readouterr().out
    assert "::notice::" in out and "run 27 at good" in out and "2 newer run(s)" in out


def test_this_commits_runs_are_asked_for_by_commit():
    asked = []
    check.choose_run("o/r", "abc", "push", get=lambda p: asked.append(p) or {"workflow_runs": [_run(1, "abc")]})
    assert asked == ["repos/o/r/actions/workflows/build-uart-test.yml/runs?head_sha=abc&per_page=100"]


def test_a_workflow_dispatch_with_no_run_of_this_commit_takes_mains_newest_success():
    runs = [_run(4, "good")]
    assert check.choose_run("o/r", "abc", "workflow_dispatch", get=lambda p: {"workflow_runs": runs})["id"] == 4


def test_an_expired_reference_is_refused_by_name(monkeypatch, capsys):
    monkeypatch.setattr(check, "choose_run", lambda repo, sha, event: _run(8, sha))
    monkeypatch.setattr(check, "gh_json", lambda p: {"artifacts": [{"name": check.ARTIFACT, "expired": True}]})
    monkeypatch.setattr(check.subprocess, "run", lambda *a, **k: pytest.fail("downloaded an expired artifact"))
    with pytest.raises(SystemExit, match="has expired"):
        check.main(["--repo", "o/r", "--sha", "abc", "--event", "push", "x.bit"])


def test_a_push_with_no_run_of_this_commit_is_refused():
    with pytest.raises(check.Refused, match="always runs"):
        check.choose_run("o/r", "abc", "push", get=lambda p: {"workflow_runs": [_run(1, "zzz")]})


def test_no_successful_main_run_is_refused():
    runs = [_run(2, "x", conclusion="failure"), _run(1, "y", branch="other")]
    with pytest.raises(check.Refused, match="succeeded"):
        check.choose_run("o/r", "abc", "pull_request", get=lambda p: {"workflow_runs": runs})


def test_only_the_configuration_data_is_compared(tmp_path):
    sync = bytes.fromhex("AA995566")
    a, b, c = tmp_path / "a.bit", tmp_path / "b.bit", tmp_path / "c.bit"
    a.write_bytes(b"header built at 10:00" + sync + b"frames")
    b.write_bytes(b"header built at 11:00!" + sync + b"frames")
    c.write_bytes(b"header built at 10:00" + sync + b"framez")
    assert check.same_configuration_data(a, b)
    assert not check.same_configuration_data(a, c)


# check_documented_build.py: a refused request does not stop it (#549)

FAKE_GH_BIN = """#!/usr/bin/env bash
echo "$*" >> "$FAKE_GH_CALLS"
n=$(wc -l < "$FAKE_GH_CALLS")
if [ "$n" -le "$FAKE_GH_FAILS" ]; then echo "HALF"; echo "gh: HTTP 503" >&2; exit 1; fi
echo '{"artifacts": []}'
"""


def _gh_on_path(tmp_path, monkeypatch, fails):
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "gh").write_text(FAKE_GH_BIN)
    (tmp_path / "bin" / "gh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_CALLS", str(tmp_path / "calls"))
    monkeypatch.setenv("FAKE_GH_FAILS", str(fails))
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("GH_API_PAUSE", "0")
    return tmp_path / "calls"


def test_a_read_refused_once_is_tried_again(tmp_path, monkeypatch, capfd):
    calls = _gh_on_path(tmp_path, monkeypatch, 1)
    assert check.gh_json("repos/o/r/actions/runs/8/artifacts") == {"artifacts": []}
    assert len(calls.read_text().splitlines()) == 2
    assert "attempt 1 of 4 of 'gh api repos/o/r/actions/runs/8/artifacts' failed" in capfd.readouterr().err


def test_a_read_refused_every_time_stops_it_with_the_error_in_the_log(tmp_path, monkeypatch, capfd):
    calls = _gh_on_path(tmp_path, monkeypatch, 99)
    with pytest.raises(check.Refused, match="see the ::error above"):
        check.gh_json("repos/o/r/actions/runs/8/artifacts")
    assert len(calls.read_text().splitlines()) == 4
    assert "::error title=gh api failed 4 times::" in capfd.readouterr().err


class _Downloads:
    """`gh run download`: each call in turn fails (leaving part of a file) or works (writing the bitstream)."""

    def __init__(self, outcomes):
        self.outcomes, self.dirs = list(outcomes), []

    def __call__(self, argv):
        dest = pathlib.Path(argv[argv.index("-D") + 1])
        assert dest.is_dir() and not any(dest.iterdir()), "each attempt starts in a new, empty directory"
        self.dirs.append(dest)
        outcome = self.outcomes.pop(0)
        (dest / check.ARTIFACT).mkdir()
        (dest / check.ARTIFACT / ("part.bit" if outcome == "fail" else "design.bit")).write_bytes(b"x")
        return subprocess.CompletedProcess(argv, 1 if outcome == "fail" else 0)


def test_a_refused_download_is_tried_again_in_a_new_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("GH_API_PAUSE", "15")
    run, slept = _Downloads(["fail", "works"]), []
    got = check.download_reference(8, "o/r", tmp_path, run=run, sleep=slept.append)
    assert [p.name for p in run.dirs] == ["attempt-1", "attempt-2"]
    assert got == run.dirs[1]
    assert [p.name for p in got.rglob("*.bit")] == ["design.bit"]  # the half-made file is not in it
    assert slept == [15]


def test_a_download_refused_every_time_stops_it_loudly(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GH_API_PAUSE", "0")
    run = _Downloads(["fail"] * 4)
    with pytest.raises(check.Refused, match="failed on all 4 attempts"):
        check.download_reference(8, "o/r", tmp_path, run=run, sleep=lambda s: None)
    assert len(run.dirs) == 4
    assert f"::error title=gh run download failed 4 times::{check.ARTIFACT} from run 8" in capsys.readouterr().out


def test_no_bare_gh_api_call_is_left_in_the_documented_path_check():
    text = (REPO / "scripts" / "check_documented_build.py").read_text()
    assert '["gh", "api"' not in text
    assert "check=True" not in text.split("def download_reference")[1].split("\ndef ")[0]
    paths = yaml.safe_load((REPO / ".github/workflows/documented-path.yml").read_text())[True]["pull_request"]["paths"]
    assert "scripts/gh_api_retry.sh" in paths  # a change to the script it reads through runs the check
