"""scripts/apt_deb_cache.py and .github/actions/install-toolchains: the toolchains' .deb files are cached, and no
file is used that the signed index does not vouch for (issue #453).

The tests run the scripts as the action's steps do, against fake `sudo`, `apt-get` and `apt-cache` programs that
read a small index (FIXTURE) and log every call; actions/cache is played by a dict. No network, no root.
"""

import hashlib
import importlib.util
import json
import os
import pathlib
import re
import subprocess
import sys

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"
ACTION_FILE = REPO / ".github" / "actions" / "install-toolchains" / "action.yml"
WORKFLOWS = REPO / ".github" / "workflows"

sys.path.insert(0, str(SCRIPTS))  # apt_deb_cache imports apt_install and install_toolchains, as it does when run
_spec = importlib.util.spec_from_file_location("apt_deb_cache", SCRIPTS / "apt_deb_cache.py")
cache = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cache)
sys.path.remove(str(SCRIPTS))

# name: (version, dependencies, contents). An epoch's ":" is "%3a" in apt's file name and absent from the pool's.
FIXTURE = {
    "yosys": ("0.60-1", ["libyosys"], "yosys the program"),
    "libyosys": ("1:0.60-1", [], "the yosys library"),
    "nextpnr-ice40": ("0.9-2", ["nextpnr-ice40-chipdb"], "nextpnr for iCE40"),
    "nextpnr-ice40-chipdb": ("0.9-2", [], "a large chip database " * 50),
    "fpga-icestorm": ("0~20250101-1", [], "icestorm"),
    "gcc-riscv64-unknown-elf": ("14.2.0+19", [], "a cross compiler " * 80),
    "picolibc-riscv64-unknown-elf": ("1.8.10-3", [], "a C library " * 60),
}

FAKE_SUDO = '#!/usr/bin/env bash\nexec "$@"\n'

FAKE_APT = r'''#!PYTHON
"""A fake apt-get and apt-cache over $FAKE_APT_INDEX, logging each call to $FAKE_APT_LOG."""
import hashlib, json, os, pathlib, sys

index = json.loads(pathlib.Path(os.environ["FAKE_APT_INDEX"]).read_text())
prog, args = pathlib.Path(sys.argv[0]).name, sys.argv[1:]
log = open(os.environ["FAKE_APT_LOG"], "a")
log.write(" ".join([prog, *args]) + "\n")


def local(name):
    p = index[name]
    return f"{name}_{p['version'].replace(':', '%3a')}_amd64.deb"


def pool(name):
    p = index[name]
    return f"pool/main/{name[0]}/{name}/{name}_{p['version'].split(':')[-1]}_amd64.deb"


def data(name):
    return index[name]["data"].encode()


if prog == "apt-cache":
    assert args[0] == "show", args
    name, version = args[1].split("=")
    p = index[name]
    assert p["version"] == version, (name, version)
    stanza = (
        f"Package: {name}\nVersion: {version}\nArchitecture: amd64\nFilename: {pool(name)}\n"
        f"Size: {len(data(name))}\nMD5sum: {hashlib.md5(data(name)).hexdigest()}\n"
        f"SHA256: {hashlib.sha256(data(name)).hexdigest()}\nDescription: x\n"
    )
    # The same file in two suites, as -updates and -security often list it, and an installed version's status.
    print(stanza + "\n" + stanza + "\n" + f"Package: {name}\nStatus: install ok installed\nVersion: 0.1\n")
    sys.exit(0)

options = {}
words = []
i = 0
while i < len(args):
    if args[i] == "-o":
        k, v = args[i + 1].split("=", 1)
        options[k] = v
        i += 2
    else:
        words.append(args[i])
        i += 1
command = next(w for w in words if not w.startswith("-"))
if command == "update":
    print("Hit:1 http://azure.archive.ubuntu.com/ubuntu resolute InRelease")
    sys.exit(0)
assert command == "install", args
archives = pathlib.Path(options.get("Dir::Cache::archives", "/var/cache/apt/archives"))
closure = []
todo = [w for w in words[words.index("install") + 1 :] if not w.startswith("-")]
while todo:
    name = todo.pop(0)
    if name not in closure:
        closure.append(name)
        todo += index[name]["deps"]
missing = [n for n in closure if not (archives / local(n)).exists()]
if "--print-uris" in words:
    for n in missing:
        md5 = hashlib.md5(data(n)).hexdigest()
        print(f"'http://azure.archive.ubuntu.com/ubuntu/{pool(n)}' {local(n)} {len(data(n))} MD5Sum:{md5}")
    sys.exit(0)
if "--no-download" in words and missing:
    print(f"E: Some files are missing and --no-download was given: {' '.join(missing)}", file=sys.stderr)
    sys.exit(100)
(archives / "partial").mkdir(exist_ok=True)
(archives / "lock").touch()
for n in missing:
    (archives / local(n)).write_bytes(index[n].get("served", index[n]["data"]).encode())
    log.write(f"fetch {local(n)}\n")
if "--download-only" not in words:
    log.write("installed " + " ".join(closure) + "\n")
'''


def _index(changes=None):
    index = {n: {"version": v, "deps": d, "data": data} for n, (v, d, data) in FIXTURE.items()}
    for name, change in (changes or {}).items():
        index[name].update(change)
    return index


def _local(name, index=None):
    version = (index or _index())[name]["version"]
    return f"{name}_{version.replace(':', '%3a')}_amd64.deb"


class Runner:
    """Runs the action's steps as the action does, in tmp_path, with the fakes on PATH."""

    def __init__(self, tmp_path, index=None, image=("ubuntu24", "20261221.1")):
        self.tmp = tmp_path
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir(parents=True)
        (bin_dir / "sudo").write_text(FAKE_SUDO)
        for name in ("apt-get", "apt-cache"):
            (bin_dir / name).write_text(FAKE_APT.replace("PYTHON", sys.executable, 1))
        for p in bin_dir.iterdir():
            p.chmod(0o755)
        self.index_file = tmp_path / "index.json"
        self.index_file.write_text(json.dumps(index or _index()))
        self.log = tmp_path / "apt.log"
        self.dir = tmp_path / "temp" / "apt-debs"
        self.env = {
            **{k: v for k, v in os.environ.items() if k not in ("ImageOS", "ImageVersion", "GITHUB_OUTPUT")},
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "FAKE_APT_INDEX": str(self.index_file),
            "FAKE_APT_LOG": str(self.log),
        }
        if image[0] is not None:
            self.env["ImageOS"] = image[0]
        if image[1] is not None:
            self.env["ImageVersion"] = image[1]

    def run(self, script, *args):
        out = self.tmp / f"output-{len(list(self.tmp.glob('output-*')))}"
        out.touch()
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / script), *args],
            env={**self.env, "GITHUB_OUTPUT": str(out)},
            capture_output=True,
            text=True,
            timeout=60,
        )
        return proc, dict(line.split("=", 1) for line in out.read_text().splitlines())

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def resolve(self, *kinds):
        proc, out = self.run("apt_deb_cache.py", "resolve", str(self.dir), *kinds)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return out["key"]

    def ci(self, store, *kinds, corrupt=None, drop=None, add=None):
        """The action: resolve, restore (from store), check, save (into store), install. Returns (failed step's
        process or None, the check's outputs). corrupt/drop/add change the restored files on a hit."""
        key = self.resolve(*kinds)
        hit = key in store
        if hit:
            for name, contents in store[key].items():
                (self.dir / name).write_bytes(contents)
            if corrupt:
                data = bytearray((self.dir / corrupt).read_bytes())
                data[len(data) // 2] ^= 0x01
                (self.dir / corrupt).write_bytes(bytes(data))
            if drop:
                (self.dir / drop).unlink()
            if add:
                (self.dir / add).write_bytes(b"something else")
        proc, out = self.run("apt_deb_cache.py", "check", str(self.dir), "true" if hit else "false")
        if proc.returncode != 0:
            return proc, out
        if out.get("save") == "true":
            store[key] = {p.name: p.read_bytes() for p in self.dir.glob("*.deb")}
        proc, _ = self.run("install_toolchains.py", "--apt-archives", str(self.dir), *kinds)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return None, out


# ---------------------------------------------------------------------------------------------------------------
# The key


def test_jobs_that_install_the_same_files_share_a_key_in_any_kind_order(tmp_path):
    a = Runner(tmp_path / "a")
    b = Runner(tmp_path / "b")
    c = Runner(tmp_path / "c")
    key = a.resolve("ice40", "riscv")
    assert key == b.resolve("riscv", "ice40")
    assert key != c.resolve("ice40")
    assert re.fullmatch(rf"apt-debs-g{cache.GENERATION}-ubuntu24-20261221\.1-[0-9a-f]{{64}}", key)


def test_a_new_version_is_a_new_key(tmp_path):
    old = Runner(tmp_path / "old").resolve("ice40")
    new = Runner(tmp_path / "new", index=_index({"nextpnr-ice40-chipdb": {"version": "0.9-3"}})).resolve("ice40")
    assert old != new


def test_the_generation_and_the_image_are_in_the_key():
    files = ["a_1_amd64.deb", "b_2_amd64.deb"]
    key = cache.cache_key(files, "ubuntu24", "1")
    assert key == cache.cache_key(list(reversed(files)), "ubuntu24", "1")
    assert key != cache.cache_key(files, "ubuntu24", "1", generation=cache.GENERATION + 1)
    assert key != cache.cache_key(files, "ubuntu24", "2")
    assert key != cache.cache_key(files, "ubuntu26", "1")
    assert key.startswith(f"apt-debs-g{cache.GENERATION}-ubuntu24-1-")


def test_the_generation_is_set_in_one_place_and_the_message_points_at_it():
    where = cache.generation_line()
    path, line = re.fullmatch(r"(\S+), line (\d+)", where).groups()
    lines = (REPO / path).read_text().splitlines()
    assert lines[int(line) - 1] == f"GENERATION = {cache.GENERATION}"
    assert "raise it by a pull request to abandon every existing entry" in lines[int(line) - 2]
    assert sum(1 for t in lines if t.startswith("GENERATION")) == 1


@pytest.mark.parametrize("image", [(None, "20261221.1"), ("ubuntu24", None), ("", "1"), (None, None)])
def test_no_image_name_or_version_fails_loudly_before_apt_runs(tmp_path, image):
    runner = Runner(tmp_path, image=image)
    proc, out = runner.run("apt_deb_cache.py", "resolve", str(runner.dir), "ice40")
    assert proc.returncode != 0
    assert "::error title=apt .deb cache (issue #453)::ImageOS and ImageVersion must both be set" in proc.stdout
    assert out == {} and runner.calls() == []


# ---------------------------------------------------------------------------------------------------------------
# A miss, then a hit


def test_a_miss_downloads_checks_and_marks_the_save(tmp_path):
    store = {}
    runner = Runner(tmp_path)
    failed, out = runner.ci(store, "ice40", "riscv")
    assert failed is None and out == {"save": "true"}
    (key,) = store
    files = {_local(n) for n in FIXTURE}  # ice40 and riscv need every fixture package
    assert set(store[key]) == files
    calls = runner.calls()
    assert sum(c == "apt-get update" for c in calls) == 1  # one update in the whole action
    assert {c.removeprefix("fetch ") for c in calls if c.startswith("fetch ")} == files
    (install,) = [c for c in calls if "--no-download" in c]
    archives = f"Dir::Cache::archives={runner.dir}"
    assert install == (
        f"apt-get -o {archives} -o APT::Keep-Downloaded-Packages=true install -y --no-download "
        "yosys nextpnr-ice40 fpga-icestorm gcc-riscv64-unknown-elf picolibc-riscv64-unknown-elf"
    )


def test_a_hit_installs_with_no_download(tmp_path):
    store = {}
    Runner(tmp_path / "first").ci(store, "ice40")
    runner = Runner(tmp_path / "second")
    failed, out = runner.ci(store, "ice40")
    assert failed is None and out == {"save": "false"}
    calls = runner.calls()
    assert not [c for c in calls if c.startswith("fetch ") or "--download-only" in c]
    assert [c for c in calls if c.startswith("installed ")] == [
        "installed yosys nextpnr-ice40 fpga-icestorm libyosys nextpnr-ice40-chipdb"
    ]
    assert sum(c == "apt-get update" for c in calls) == 1
    install = next(c for c in calls if " install " in c and "--print-uris" not in c)
    assert install.endswith("install -y --no-download yosys nextpnr-ice40 fpga-icestorm")


def test_a_changed_byte_in_a_restored_file_fails_with_everything_needed_and_installs_nothing(tmp_path):
    store = {}
    Runner(tmp_path / "first").ci(store, "ice40")
    (key,) = store
    runner = Runner(tmp_path / "second")
    bad = _local("nextpnr-ice40-chipdb")
    failed, out = runner.ci(store, "ice40", corrupt=bad)
    assert failed is not None and failed.returncode != 0
    good = hashlib.sha256(FIXTURE["nextpnr-ice40-chipdb"][2].encode()).hexdigest()
    got = hashlib.sha256((runner.dir / bad).read_bytes()).hexdigest()
    (error,) = [line for line in failed.stdout.splitlines() if line.startswith("::error")]
    assert bad in error and f"sha256 expected {good}, got {got}" in error and f"key {key}" in error
    size = len(FIXTURE["nextpnr-ice40-chipdb"][2])
    assert f"size expected {size}, got {size}" in error
    assert f"raise the cache generation ({cache.generation_line()})" in error
    assert out == {}  # no save
    assert not [c for c in runner.calls() if c.startswith(("fetch ", "installed "))]
    assert not [c for c in runner.calls() if " install " in c and "--print-uris" not in c]


def test_a_restored_set_without_one_file_fails(tmp_path):
    store = {}
    Runner(tmp_path / "first").ci(store, "ice40")
    runner = Runner(tmp_path / "second")
    failed, _ = runner.ci(store, "ice40", drop=_local("fpga-icestorm"))
    assert failed is not None and failed.returncode != 0
    assert f"lacks {_local('fpga-icestorm')}, which should have been restored from the cache" in failed.stdout
    assert "raise the cache generation" in failed.stdout
    assert not [c for c in runner.calls() if c.startswith(("fetch ", "installed "))]


def test_a_restored_file_not_in_the_list_fails(tmp_path):
    store = {}
    Runner(tmp_path / "first").ci(store, "ice40")
    runner = Runner(tmp_path / "second")
    failed, _ = runner.ci(store, "ice40", add="intruder_1_amd64.deb")
    assert failed is not None and "intruder_1_amd64.deb" in failed.stdout and "::error" in failed.stdout
    assert not [c for c in runner.calls() if c.startswith(("fetch ", "installed "))]


def test_a_download_that_does_not_match_the_index_fails_and_is_not_saved(tmp_path):
    served = "the yosys library, changed"
    index = _index({"libyosys": {"served": served}})
    store = {}
    runner = Runner(tmp_path, index=index)
    failed, out = runner.ci(store, "openxc7")
    assert failed is not None and failed.returncode != 0
    assert store == {} and out == {}
    bad = _local("libyosys")
    assert bad == "libyosys_1%3a0.60-1_amd64.deb"
    good = hashlib.sha256(FIXTURE["libyosys"][2].encode()).hexdigest()
    assert f"{bad} (downloaded by apt) does not match" in failed.stdout
    assert f"sha256 expected {good}, got {hashlib.sha256(served.encode()).hexdigest()}" in failed.stdout
    assert "it is not saved to the cache" in failed.stdout
    assert not [c for c in runner.calls() if c.startswith("installed ")]


def test_a_hit_value_other_than_true_is_a_miss_and_a_dirty_directory_on_a_miss_fails(tmp_path):
    runner = Runner(tmp_path)
    runner.resolve("ice40")
    (runner.dir / "left_1_amd64.deb").write_bytes(b"x")
    proc, out = runner.run("apt_deb_cache.py", "check", str(runner.dir), "")
    assert proc.returncode != 0 and "not empty on a cache miss" in proc.stdout and out == {}
    assert not [c for c in runner.calls() if "--download-only" in c]


def test_the_resolved_list_is_asked_against_an_empty_archives_directory(tmp_path):
    """apt leaves a file it already has out of --print-uris, good or bad: the list must not depend on it."""
    runner = Runner(tmp_path)
    runner.dir.mkdir(parents=True)
    (runner.dir / _local("yosys")).write_bytes(b"a corrupt yosys")
    runner.resolve("openxc7")
    manifest = json.loads(cache.manifest_path(runner.dir).read_text())
    assert [d["file"] for d in manifest["debs"]] == [_local("yosys"), _local("libyosys")]
    (uris,) = [c for c in runner.calls() if "--print-uris" in c]
    assert f"Dir::Cache::archives={runner.dir}" not in uris and "Dir::Cache::archives=" in uris


def test_index_entry_needs_the_pool_file_and_matching_stanzas(monkeypatch):
    stanza = "Package: p\nVersion: 1\nFilename: pool/p_1_amd64.deb\nSize: 3\nSHA256: " + "a" * 64 + "\n"
    other = stanza.replace("a" * 64, "b" * 64)

    def show(out):
        monkeypatch.setattr(cache.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, out, ""))

    show(stanza + "\n" + stanza)
    entry = cache.index_entry("http://m/pool/p_1_amd64.deb", "p_1_amd64.deb", 3)
    assert entry["sha256"] == "a" * 64 and entry["filename"] == "pool/p_1_amd64.deb"
    show(stanza + "\n" + other)
    with pytest.raises(cache.Failed, match="2 different index entries"):
        cache.index_entry("http://m/pool/p_1_amd64.deb", "p_1_amd64.deb", 3)
    show(stanza)
    with pytest.raises(cache.Failed, match="0 different index entries"):
        cache.index_entry("http://m/pool/q_1_amd64.deb", "p_1_amd64.deb", 3)
    with pytest.raises(cache.Failed, match="size 4"):
        cache.index_entry("http://m/pool/p_1_amd64.deb", "p_1_amd64.deb", 4)


# ---------------------------------------------------------------------------------------------------------------
# The action and the scripts around it


def test_the_action_restores_checks_saves_and_installs_in_that_order():
    action = yaml.safe_load(ACTION_FILE.read_text())
    assert action["runs"]["using"] == "composite" and action["inputs"]["kinds"]["required"] is True
    resolve, restore, check, save, install = action["runs"]["steps"]
    # actions are pinned as the workflows pin actions/checkout
    checkout = {u for w in WORKFLOWS.glob("*.yml") for u in re.findall(r"uses: (actions/checkout@\S+)", w.read_text())}
    assert checkout == {"actions/checkout@v4"}
    assert restore["uses"] == "actions/cache/restore@v4" and save["uses"] == "actions/cache/save@v4"
    path = "${{ runner.temp }}/apt-debs/*.deb"
    key = "${{ steps.resolve.outputs.key }}"
    assert restore["with"] == {"path": path, "key": key} and save["with"] == {"path": path, "key": key}
    assert resolve["id"] == "resolve" and restore["id"] == "restore" and check["id"] == "check"
    assert (
        resolve["run"] == 'python3 "$GITHUB_WORKSPACE/scripts/apt_deb_cache.py" resolve "$RUNNER_TEMP/apt-debs" $KINDS'
    )
    assert (
        check["run"]
        == 'python3 "$GITHUB_WORKSPACE/scripts/apt_deb_cache.py" check "$RUNNER_TEMP/apt-debs" "$CACHE_HIT"'
    )
    assert check["env"] == {"CACHE_HIT": "${{ steps.restore.outputs.cache-hit }}"}
    assert save["if"] == "steps.check.outputs.save == 'true'"
    assert all(s.get("shell") == "bash" for s in (resolve, check, install))
    assert "if" not in check and "if" not in install and "if" not in resolve and "if" not in restore
    assert "restore-keys" not in restore["with"]  # only an exact key is a hit


def test_apt_install_from_archives_runs_no_update_and_cli_usage(tmp_path):
    runner = Runner(tmp_path)
    runner.dir.mkdir(parents=True)
    proc, _ = runner.run("apt_install.py", "--from-archives", str(runner.dir), "fpga-icestorm")
    assert proc.returncode != 0  # nothing in the directory: --no-download fails, nothing fetched
    assert runner.calls() == [
        f"apt-get -o Dir::Cache::archives={runner.dir} -o APT::Keep-Downloaded-Packages=true install -y"
        " --no-download fpga-icestorm"
    ]
    for argv in (["--from-archives"], ["--from-archives", str(runner.dir)], [], ["--from-archive", "x", "yosys"]):
        proc, _ = runner.run("apt_install.py", *argv)
        assert proc.returncode != 0 and "usage" in proc.stderr, argv


def test_install_toolchains_hands_the_archives_to_apt_install(monkeypatch):
    install = cache.install_toolchains
    ran = []
    monkeypatch.setattr(install, "_run", ran.append)
    install.main(["--apt-archives", "/t/apt-debs", "ice40"])
    assert ran == [
        [sys.executable, str(SCRIPTS / "apt_install.py"), "--from-archives", "/t/apt-debs", *install.APT["ice40"]]
    ]
    with pytest.raises(SystemExit, match="usage"):
        install.main(["--apt-archives"])
    with pytest.raises(SystemExit, match="usage"):
        install.main(["--apt-archives", "/t/apt-debs"])
