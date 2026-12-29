"""Tests for packaging/release.py: each build's debs go to that build's own `build-<version>` release.

What must hold:

  * the release is the build's own, tagged `build-<version>` at the built commit, never a `v*` series tag;
  * a file any release already carries is never uploaded again, to this release or another;
  * two workflows of one build can both publish: the one that finds the release already made does not fail;
  * a real failure (auth, network, a tag the ruleset refuses) is reported, not taken for one of the above.
"""

import hashlib
import importlib.util
import json
import os
import pathlib
import subprocess

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, REPO / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rel = _load("packaging/release.py", "packaging_release")
COMMIT = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch):
    """No test waits out the 15 s between attempts; the tests of the pause set it themselves."""
    monkeypatch.setenv("GH_API_PAUSE", "0")
    monkeypatch.delenv("GH_API_ATTEMPTS", raising=False)


def whole(data=b"x"):
    """An asset as GitHub lists it once an upload is complete."""
    return {"state": "uploaded", "size": len(data), "digest": "sha256:" + hashlib.sha256(data).hexdigest()}


class FakeGh:
    """GitHub's releases: {tag: {asset name: {state, size, digest}}}, oldest first; given as {tag: names}, each asset
    is whole and holds b"x".

    `race`: assets whose upload GitHub stored although it answered with a refusal. `elsewhere`: {asset: tag}, assets
    another run puts on that (older) release while ours is being uploaded. `fail`: {kind: outcomes}, where kind is
    "list" (any `gh api` read) or a `gh release` subcommand, and each outcome, used in turn before the call works, is
    "refuse" (refused, nothing done) or "refuse-after" (refused after GitHub did it)."""

    def __init__(self, releases=None, race=(), create_race=False, elsewhere=None, fail=None):
        self.releases = {tag: {n: whole() for n in assets} for tag, assets in (releases or {}).items()}
        self.race, self.create_race, self.calls = set(race), create_race, []
        self.elsewhere = dict(elsewhere or {})
        self.fail = {k: list(v) for k, v in (fail or {}).items()}

    def names(self):
        return {tag: set(assets) for tag, assets in self.releases.items()}

    def __call__(self, *args):
        self.calls.append(args)
        kind = "list" if args[0] == "api" else args[1]
        plan = self.fail.get(kind)
        outcome = plan.pop(0) if plan else "works"
        if outcome == "refuse":
            raise rel.ReleaseError(f"gh {kind}: HTTP 503: No server is currently available to service your request")
        out = self._do(args)
        if outcome == "refuse-after":
            raise rel.ReleaseError(f"gh {kind}: HTTP 502: the answer was lost after GitHub did it")
        return out

    def _do(self, args):
        if args[0] == "api":
            jq = args[-1]
            if jq == getattr(rel, "LISTING", None):
                return "\n".join(
                    json.dumps({"tag": tag, "created": f"2026-10-03T00:00:{i:02d}Z",
                                "assets": [{"name": n, **meta} for n, meta in assets.items()]})
                    for i, (tag, assets) in enumerate(self.releases.items())
                )  # fmt: skip
            if "select(" in jq:  # main's carriers() before #549: the releases with one asset, created_at order
                name = jq.split('.name == "')[1].split('"')[0]
                return "\n".join(
                    f"2026-10-03T00:00:{i:02d}Z {tag}" for i, (tag, a) in enumerate(self.releases.items()) if name in a
                )
            return "\n".join(sorted(n for assets in self.releases.values() for n in assets))  # main's published()
        if args[:2] == ("release", "view"):  # main's _exists() before #549
            if args[2] not in self.releases:
                raise rel.ReleaseError("gh release view: release not found")
            return ""
        if args[:2] == ("release", "create"):
            if args[2] in self.releases:
                raise rel.ReleaseError(f"gh release create: a release with the same tag name already exists: {args[2]}")
            self.releases[args[2]] = {}
            if self.create_race:  # the other workflow of this build made it between our look and our create
                raise rel.ReleaseError("gh release create: HTTP 422: Validation Failed (already_exists)")
            return ""
        if args[:2] == ("release", "delete-asset"):
            if args[3] not in self.releases[args[2]]:
                raise rel.ReleaseError(f"gh release delete-asset: asset {args[3]} not found in release {args[2]}")
            del self.releases[args[2]][args[3]]
            return ""
        if args[:2] == ("release", "upload"):
            assert "--clobber" not in args, "a published file is never replaced"
            path = pathlib.Path(args[3])
            name = path.name
            if name in self.elsewhere:
                self.releases[self.elsewhere.pop(name)][name] = whole()
            if name in self.releases[args[2]]:
                raise rel.ReleaseError(f"gh release upload: asset under the same name already exists: [{name}]")
            self.releases[args[2]][name] = whole(path.read_bytes())
            if name in self.race:
                raise rel.ReleaseError("gh release upload: HTTP 502: the answer was lost")
            return ""
        raise AssertionError(args)

    def made(self, kind):
        return [c for c in self.calls if c[:2] == ("release", kind)]

    def created(self):
        return self.made("create")


def _deb(tmp_path, name):
    path = tmp_path / name
    path.write_bytes(b"x")
    return path


def test_a_build_gets_its_own_release_at_the_built_commit(tmp_path):
    gh = FakeGh({"v0.0": {"old_0.0.post1_all.deb"}})
    deb = _deb(tmp_path, "x_0.0.post7_all.deb")
    assert rel.publish([deb], "0.0.post7", COMMIT, gh=gh) == ["x_0.0.post7_all.deb"]
    (create,) = gh.created()
    assert create[2] == "build-0.0.post7"
    assert create[create.index("--target") + 1] == COMMIT
    assert "--prerelease" in create
    assert gh.names()["build-0.0.post7"] == {"x_0.0.post7_all.deb"}
    assert gh.names()["v0.0"] == {"old_0.0.post1_all.deb"}


def test_a_file_any_release_already_carries_is_not_published_again(tmp_path):
    """The Acorn's bitstreams deb, or a driver package of a push that did not touch the driver: its name and
    version did not move, and a rebuild's bytes differ."""
    gh = FakeGh({"v0.0": {"pinned_20261001+gabc_all.deb"}, "build-0.0.post6": {"driver_0.0.post5_all.deb"}})
    debs = [
        _deb(tmp_path, n) for n in ("pinned_20261001+gabc_all.deb", "driver_0.0.post5_all.deb", "x_0.0.post7_all.deb")
    ]
    assert rel.publish(debs, "0.0.post7", COMMIT, gh=gh) == ["x_0.0.post7_all.deb"]
    assert gh.names()["build-0.0.post7"] == {"x_0.0.post7_all.deb"}


def test_a_build_with_nothing_new_makes_no_release(tmp_path):
    """The daily run of a commit whose packages are all published already."""
    gh = FakeGh({"build-0.0.post7": {"x_0.0.post7_all.deb"}})
    assert rel.publish([_deb(tmp_path, "x_0.0.post7_all.deb")], "0.0.post7", COMMIT, gh=gh) == []
    assert not gh.created()


def test_the_second_workflow_of_a_build_adds_to_the_release_the_first_made(tmp_path):
    gh = FakeGh({"build-0.0.post7": {"x_0.0.post7_all.deb"}})
    rel.publish([_deb(tmp_path, "y_0.0.post7_arm64.deb")], "0.0.post7", COMMIT, gh=gh)
    assert not gh.created()
    assert gh.names()["build-0.0.post7"] == {"x_0.0.post7_all.deb", "y_0.0.post7_arm64.deb"}


def test_losing_the_race_to_create_the_release_is_not_a_failure(tmp_path):
    gh = FakeGh(create_race=True)
    rel.publish([_deb(tmp_path, "y_0.0.post7_arm64.deb")], "0.0.post7", COMMIT, gh=gh)
    assert gh.names()["build-0.0.post7"] == {"y_0.0.post7_arm64.deb"}


def test_a_create_the_tag_ruleset_refuses_is_a_failure(tmp_path):
    """Until the tag ruleset admits `build-*`, creating the release fails and must say so."""

    class Refused(FakeGh):
        def __call__(self, *args):
            if args[:2] == ("release", "create"):
                self.calls.append(args)
                raise rel.ReleaseError("gh release create: HTTP 422: Repository rule violations found")
            return super().__call__(*args)

    with pytest.raises(rel.ReleaseError, match="rule violations"):
        rel.publish([_deb(tmp_path, "x_0.0.post7_all.deb")], "0.0.post7", COMMIT, gh=Refused())


def test_an_upload_another_run_made_meanwhile_is_not_a_failure(tmp_path):
    gh = FakeGh(race={"x_0.0.post7_all.deb"})
    rel.publish([_deb(tmp_path, "x_0.0.post7_all.deb")], "0.0.post7", COMMIT, gh=gh)


def test_a_file_another_commit_s_run_put_on_an_older_release_meanwhile_is_kept_there_only(tmp_path):
    # Runs of different commits are not serialised: the other one's upload lands between our check and ours.
    gh = FakeGh({"build-0.0.post6": set()}, elsewhere={"x_0.0.post5_all.deb": "build-0.0.post6"})
    deb = _deb(tmp_path, "x_0.0.post5_all.deb")
    assert rel.publish([deb], "0.0.post7", COMMIT, gh=gh) == []
    assert gh.names() == {"build-0.0.post6": {"x_0.0.post5_all.deb"}, "build-0.0.post7": set()}


def test_a_file_published_while_earlier_files_uploaded_is_not_uploaded_again(tmp_path):
    gh = FakeGh({"build-0.0.post6": set()})
    a, b = _deb(tmp_path, "a_0.0.post7_all.deb"), _deb(tmp_path, "b_0.0.post5_all.deb")
    real = gh.__call__

    def other_run_publishes_b(*args):
        if args[:2] == ("release", "upload") and args[3].endswith("a_0.0.post7_all.deb"):
            gh.releases["build-0.0.post6"]["b_0.0.post5_all.deb"] = whole()
        return real(*args)

    assert rel.publish([a, b], "0.0.post7", COMMIT, gh=other_run_publishes_b) == ["a_0.0.post7_all.deb"]
    assert gh.names()["build-0.0.post7"] == {"a_0.0.post7_all.deb"}


def test_an_upload_that_really_failed_is_a_failure(tmp_path):
    class Broken(FakeGh):
        def __call__(self, *args):
            if args[:2] == ("release", "upload"):
                raise rel.ReleaseError("gh release upload: HTTP 500")
            return super().__call__(*args)

    with pytest.raises(rel.ReleaseError, match="500"):
        rel.publish([_deb(tmp_path, "x_0.0.post7_all.deb")], "0.0.post7", COMMIT, gh=Broken())


def test_an_asset_is_uploaded_under_the_name_github_stores(tmp_path):
    """GitHub turns `~` into a dot. Uploaded as built, the next run would not find it and would upload again."""
    assert rel.stored_name("p_0.0.post7~deb12_armhf.deb") == "p_0.0.post7.deb12_armhf.deb"
    assert rel.stored_name("p_20261001+gabc_all.deb") == "p_20261001+gabc_all.deb"
    gh = FakeGh()
    deb = _deb(tmp_path, "p_0.0.post7~deb12_armhf.deb")
    rel.publish([deb], "0.0.post7", COMMIT, gh=gh)
    assert gh.names()["build-0.0.post7"] == {"p_0.0.post7.deb12_armhf.deb"}
    assert rel.publish([deb], "0.0.post7", COMMIT, gh=gh) == []


def test_two_files_stored_under_one_name_are_refused(tmp_path):
    a = _deb(tmp_path, "p_1~a_all.deb")
    (tmp_path / "other").mkdir()
    b = _deb(tmp_path / "other", "p_1.a_all.deb")
    with pytest.raises(rel.ReleaseError, match="both be stored"):
        rel.publish([a, b], "0.0.post7", COMMIT, gh=FakeGh())


def test_a_release_listing_that_fails_is_reported_as_itself(tmp_path):
    """Only a missing release is created; an auth or network failure of the listing must not turn into a bogus
    create. (The listing's own retries are scripts/gh_api_retry.sh's, run by gh(): see the tests of gh() below.)"""
    gh = FakeGh(fail={"list": ["works", "refuse"]})  # published() works; the look before the create is refused
    with pytest.raises(rel.ReleaseError, match="503"):
        rel.publish([_deb(tmp_path, "x_0.0.post7_all.deb")], "0.0.post7", COMMIT, gh=gh)
    assert not gh.created()


# -- a refused write is repeated only after a fresh listing shows its effect is not there (#549) ----------------


class Pauses(list):
    def __call__(self, seconds):
        self.append(seconds)


@pytest.mark.parametrize("kind", ["create", "upload"])
def test_a_write_refused_once_with_nothing_done_is_tried_again(tmp_path, kind, monkeypatch):
    monkeypatch.setenv("GH_API_PAUSE", "15")
    gh, pauses = FakeGh(fail={kind: ["refuse"]}), Pauses()
    deb = _deb(tmp_path, "x_0.0.post7_all.deb")
    assert rel.publish([deb], "0.0.post7", COMMIT, gh=gh, sleep=pauses) == ["x_0.0.post7_all.deb"]
    assert len(gh.made(kind)) == 2
    assert pauses == [15]
    assert gh.names()["build-0.0.post7"] == {"x_0.0.post7_all.deb"}


@pytest.mark.parametrize(
    "kind, what",
    [("create", "creating build-0.0.post7"), ("upload", "uploading x_0.0.post7_all.deb to build-0.0.post7")],
)
def test_a_write_refused_every_time_fails_naming_it(tmp_path, kind, what, monkeypatch):
    monkeypatch.setenv("GH_API_PAUSE", "15")
    gh, pauses = FakeGh(fail={kind: ["refuse"] * 4}), Pauses()
    with pytest.raises(rel.ReleaseError, match=f"^{what} failed on all 4 attempts, 15 s apart; the last error: .*503"):
        rel.publish([_deb(tmp_path, "x_0.0.post7_all.deb")], "0.0.post7", COMMIT, gh=gh, sleep=pauses)
    assert len(gh.made(kind)) == 4
    assert pauses == [15, 15, 15]


def test_a_create_refused_after_github_made_it_is_not_made_twice(tmp_path, capsys):
    gh = FakeGh(fail={"create": ["refuse-after"]})
    assert rel.publish([_deb(tmp_path, "x_0.0.post7_all.deb")], "0.0.post7", COMMIT, gh=gh) == ["x_0.0.post7_all.deb"]
    assert len(gh.created()) == 1
    assert "build-0.0.post7 exists: made meanwhile" in capsys.readouterr().out


def test_an_upload_refused_after_github_stored_it_is_not_uploaded_twice_and_is_kept(tmp_path, capsys):
    gh = FakeGh(fail={"upload": ["refuse-after"]})
    deb = _deb(tmp_path, "x_0.0.post7_all.deb")
    assert rel.publish([deb], "0.0.post7", COMMIT, gh=gh) == ["x_0.0.post7_all.deb"]
    assert len(gh.made("upload")) == 1
    assert gh.releases["build-0.0.post7"]["x_0.0.post7_all.deb"] == whole(deb.read_bytes())
    assert "is on build-0.0.post7, whole: the refused upload stored it" in capsys.readouterr().out


def test_a_stored_upload_found_after_a_refusal_is_checked_against_older_releases(tmp_path):
    """A behaviour change (#549). Before, a refused upload whose file was then found anywhere was taken for another
    run's and skipped: the copy this run had just stored stayed on this release even when an older release also
    carried it. Now a copy found on this release, whole and with this file's bytes, is this run's, and the rule for
    an older release applies to it."""
    gh = FakeGh(
        {"build-0.0.post6": set()}, race={"x_0.0.post5_all.deb"}, elsewhere={"x_0.0.post5_all.deb": "build-0.0.post6"}
    )
    assert rel.publish([_deb(tmp_path, "x_0.0.post5_all.deb")], "0.0.post7", COMMIT, gh=gh) == []
    assert gh.names() == {"build-0.0.post6": {"x_0.0.post5_all.deb"}, "build-0.0.post7": set()}


@pytest.mark.parametrize(
    "broken, found",
    [
        ({"size": 2}, "found state uploaded, 2 bytes, sha256:"),
        ({"digest": "sha256:" + "0" * 64}, "found state uploaded, 3 bytes, sha256:" + "0" * 64),
        ({"state": "starter"}, "found state starter, 3 bytes, sha256:"),
    ],
    ids=["other size", "other digest", "state not uploaded"],
)
def test_a_copy_on_this_release_that_is_not_this_file_whole_stops_and_nothing_is_deleted(tmp_path, broken, found):
    deb = tmp_path / "x_0.0.post7_all.deb"
    deb.write_bytes(b"deb")

    class Broken(FakeGh):  # the refused upload left a copy that is not this file, whole
        def _do(self, args):
            out = super()._do(args)
            if args[:2] == ("release", "upload"):
                self.releases[args[2]]["x_0.0.post7_all.deb"].update(broken)
            return out

    gh = Broken(fail={"upload": ["refuse-after"]})
    with pytest.raises(rel.ReleaseError) as e:
        rel.publish([deb], "0.0.post7", COMMIT, gh=gh)
    message = str(e.value)
    want = whole(b"deb")
    assert message.startswith("release build-0.0.post7 carries an asset x_0.0.post7_all.deb that is not this build's")
    assert f"expected state uploaded, 3 bytes, {want['digest']}; " in message
    assert found in message
    assert "Nothing was deleted or replaced. Look at x_0.0.post7_all.deb on the release build-0.0.post7" in message
    assert len(gh.made("upload")) == 1
    assert not gh.made("delete-asset")
    assert "x_0.0.post7_all.deb" in gh.releases["build-0.0.post7"]


@pytest.mark.parametrize("theirs", [b"x", b"another build's bytes"], ids=["same bytes", "other bytes"])
def test_a_refused_upload_whose_file_another_run_published_elsewhere_is_left_there(tmp_path, capsys, theirs):
    """Refused with nothing stored here, while another run put the file on an older release: that copy stays, this
    release gets none, and nothing is deleted. Their bytes may differ from ours (another build): still theirs."""

    class Theirs(FakeGh):
        def __call__(self, *args):
            if args[:2] == ("release", "upload") and not self.made("upload"):
                self.calls.append(args)
                self.releases["build-0.0.post6"]["x_0.0.post5_all.deb"] = whole(theirs)  # the other run, meanwhile
                raise rel.ReleaseError("gh upload: HTTP 503: nothing stored")
            return super().__call__(*args)

    gh = Theirs({"build-0.0.post6": set()})
    assert rel.publish([_deb(tmp_path, "x_0.0.post5_all.deb")], "0.0.post7", COMMIT, gh=gh) == []
    assert len(gh.made("upload")) == 1
    assert not gh.made("delete-asset")
    assert gh.names() == {"build-0.0.post6": {"x_0.0.post5_all.deb"}, "build-0.0.post7": set()}
    assert gh.releases["build-0.0.post6"]["x_0.0.post5_all.deb"] == whole(theirs)
    assert "published meanwhile by another run: x_0.0.post5_all.deb" in capsys.readouterr().out


def test_a_refused_write_whose_look_after_also_fails_names_both(tmp_path):
    gh = FakeGh(fail={"create": ["refuse"], "list": ["works", "works", "refuse"]})
    with pytest.raises(rel.ReleaseError, match=r"^creating build-0\.0\.post7 was refused \(.*503.*\), and the look"):
        rel.publish([_deb(tmp_path, "x_0.0.post7_all.deb")], "0.0.post7", COMMIT, gh=gh)


def _older_release_race(fail):
    """This run's copy lands on build-0.0.post7 while another run puts the same file on the older build-0.0.post6:
    this run must delete its own copy."""
    return FakeGh({"build-0.0.post6": set()}, elsewhere={"x_0.0.post5_all.deb": "build-0.0.post6"}, fail=fail)


def test_a_delete_refused_once_with_nothing_done_is_tried_again(tmp_path):
    gh = _older_release_race({"delete-asset": ["refuse"]})
    assert rel.publish([_deb(tmp_path, "x_0.0.post5_all.deb")], "0.0.post7", COMMIT, gh=gh) == []
    assert len(gh.made("delete-asset")) == 2
    assert gh.names() == {"build-0.0.post6": {"x_0.0.post5_all.deb"}, "build-0.0.post7": set()}


def test_a_delete_refused_after_github_did_it_is_not_repeated(tmp_path):
    gh = _older_release_race({"delete-asset": ["refuse-after"]})
    assert rel.publish([_deb(tmp_path, "x_0.0.post5_all.deb")], "0.0.post7", COMMIT, gh=gh) == []
    assert len(gh.made("delete-asset")) == 1
    assert gh.names() == {"build-0.0.post6": {"x_0.0.post5_all.deb"}, "build-0.0.post7": set()}


def test_a_delete_refused_every_time_fails_and_says_which(tmp_path):
    """Two releases carrying one name with different bytes is what the rule forbids: it must not pass quietly."""
    gh = _older_release_race({"delete-asset": ["refuse"] * 4})
    failed = r"^deleting x_0\.0\.post5_all\.deb from build-0\.0\.post7 failed on all 4"
    with pytest.raises(rel.ReleaseError, match=failed):
        rel.publish([_deb(tmp_path, "x_0.0.post5_all.deb")], "0.0.post7", COMMIT, gh=gh)
    assert len(gh.made("delete-asset")) == 4


@pytest.mark.parametrize("attempts", ["0", "08", "x", ""])
def test_retry_settings_it_cannot_use_stop_before_any_write(tmp_path, monkeypatch, attempts):
    monkeypatch.setenv("GH_API_ATTEMPTS", attempts)
    gh = FakeGh()
    with pytest.raises(rel.ReleaseError, match="GH_API_ATTEMPTS must be"):
        rel.publish([_deb(tmp_path, "x_0.0.post7_all.deb")], "0.0.post7", COMMIT, gh=gh)
    assert not gh.created()


# -- gh(): reads through scripts/gh_api_retry.sh, writes once ----------------------------------------------------

FAKE_GH_BIN = """#!/usr/bin/env bash
echo "$*" >> "$FAKE_GH_CALLS"
n=$(wc -l < "$FAKE_GH_CALLS")
if [ "$n" -le "$FAKE_GH_FAILS" ]; then echo "HALF"; echo "gh: HTTP 503" >&2; exit 1; fi
echo "good output"
"""


def _gh_on_path(tmp_path, monkeypatch, fails):
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "gh").write_text(FAKE_GH_BIN)
    (tmp_path / "bin" / "gh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_CALLS", str(tmp_path / "calls"))
    monkeypatch.setenv("FAKE_GH_FAILS", str(fails))
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    return tmp_path / "calls"


def test_a_read_refused_once_is_tried_again_by_the_script(tmp_path, monkeypatch, capsys):
    calls = _gh_on_path(tmp_path, monkeypatch, 1)
    assert rel.gh("api", "repos/o/r/releases", "--jq", ".x") == "good output\n"
    assert calls.read_text().splitlines() == ["api repos/o/r/releases --jq .x"] * 2
    assert "attempt 1 of 4 of 'gh api repos/o/r/releases' failed (exit 1)" in capsys.readouterr().err


def test_a_read_refused_every_time_fails_loudly(tmp_path, monkeypatch):
    calls = _gh_on_path(tmp_path, monkeypatch, 99)
    with pytest.raises(rel.ReleaseError, match="::error title=gh api failed 4 times::'gh api repos/o/r/releases'") as e:
        rel.gh("api", "repos/o/r/releases")
    assert len(calls.read_text().splitlines()) == 4
    # Only the script's last line (its ::error) goes into the error: the attempts are in the log already (#549).
    assert "attempt 1 of 4" not in str(e.value)


def test_a_write_is_run_once_by_gh_and_not_by_the_script(tmp_path, monkeypatch):
    calls = _gh_on_path(tmp_path, monkeypatch, 1)
    with pytest.raises(rel.ReleaseError, match="503"):
        rel.gh("release", "upload", "build-0.0.post7", "x.deb")
    assert calls.read_text().splitlines() == ["release upload build-0.0.post7 x.deb"]


def test_no_write_uses_clobber():
    """A published file is never replaced."""
    assert "clobber" not in (REPO / "packaging" / "release.py").read_text().replace("Never --clobber", "")


# -- the version ---------------------------------------------------------------------------------------------


def _git(repo, *args):
    env = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "PATH": "/usr/bin:/bin"}
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]
    return subprocess.run(
        ["git", "-C", str(repo), *ident, *args], check=True, capture_output=True, text=True, env=env
    ).stdout.strip()


def test_a_build_tag_is_never_taken_for_the_series_tag(tmp_path):
    """The version counts from the `vX.Y` tag. A `build-*` tag nearer to HEAD must not become its base, and
    the version must be the one the debs carry (packaging/acorn-pcie/build_debs.py's)."""
    debs = _load("packaging/acorn-pcie/build_debs.py", "acorn_pcie_build_debs")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "root")
    _git(tmp_path, "tag", "v0.0")
    assert rel.repo_version(tmp_path) == "0.0"
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "one")
    _git(tmp_path, "tag", "build-0.0.post1")
    _git(tmp_path, "tag", "-a", "-m", "annotated", "build-annotated")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "two")
    assert rel.repo_version(tmp_path) == debs.git_version(tmp_path) == "0.0.post2"
    assert rel.head_commit(tmp_path) == _git(tmp_path, "rev-parse", "HEAD")


def test_no_series_tag_is_an_error_not_a_guess(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "root")
    with pytest.raises(rel.ReleaseError, match="shallow clone"):
        rel.repo_version(tmp_path)


def test_listings_ask_for_the_largest_page():
    """Every listing reads every release, and there is one more per push: 100 a page is the fewest requests."""
    calls = []

    def gh(*args):
        calls.append(args)
        return ""

    rel.published(gh)
    rel.carriers("x_0.0.post7_all.deb", gh)
    assert [c[1] for c in calls] == ["repos/{owner}/{repo}/releases?per_page=100"] * 2
    assert all("--paginate" in c for c in calls)


def test_an_upload_no_release_lists_is_an_error(tmp_path):
    class Unlisted(FakeGh):  # after the upload, no release lists the asset
        def __call__(self, *args):
            if args[0] == "api" and self.made("upload"):
                return ""
            return super().__call__(*args)

    deb = tmp_path / "x_0.0.post7_all.deb"
    deb.write_bytes(b"deb")
    with pytest.raises(rel.ReleaseError, match="no release lists it"):
        rel.publish([deb], "0.0.post7", COMMIT, Unlisted())


# -- a copy that is not whole (#551) --------------------------------------------------------------------------------

NOT_WHOLE = [
    {"state": "starter"},  # GitHub's upload docs: "an empty asset with a state of `starter`"
    {"state": "open"},  # the schema's other state
    {"digest": None},
    {"size": 0},
    {"digest": "md5:0"},
]
NOT_WHOLE_IDS = ["state starter", "state open", "no digest", "size 0", "not a sha256 digest"]
LOOK = "1. Look at {name} on the release {tag}"
APT = (
    "2. before deleting, check whether fpgas-online/apt already pulled {name} from {tag}, since it would then hold "
    "those bytes"
)
DELETE = (
    "3. if it is a partial upload (GitHub's documentation says an asset left by a failed upload can be safely "
    "deleted), delete that asset by hand and run this job again."
)


def _with(gh, tag, name, broken):
    gh.releases[tag][name].update(broken)
    return gh


@pytest.mark.parametrize("broken", NOT_WHOLE, ids=NOT_WHOLE_IDS)
def test_a_copy_on_an_older_release_that_is_not_whole_stops_before_anything(tmp_path, broken):
    """Before #551 such a copy counted as published: the file was left out on this run and every later one."""
    name = "x_0.0.post5_all.deb"
    gh = _with(FakeGh({"build-0.0.post6": {name}}), "build-0.0.post6", name, broken)
    with pytest.raises(rel.ReleaseError) as e:
        rel.publish([_deb(tmp_path, name), _deb(tmp_path, "y_0.0.post7_all.deb")], "0.0.post7", COMMIT, gh=gh)
    message = str(e.value)
    assert message.startswith(f"release build-0.0.post6 carries an asset {name} that is not whole: state ")
    assert LOOK.format(name=name, tag="build-0.0.post6") in message
    assert DELETE in message
    assert APT.format(tag="build-0.0.post6", name=name) in message
    assert message.endswith(
        "Nothing was deleted or replaced, and nothing more was uploaded by this run (for build-0.0.post7)."
    )
    assert not gh.created() and not gh.made("upload") and not gh.made("delete-asset")
    assert gh.releases["build-0.0.post6"][name]["state"] == broken.get("state", "uploaded")  # left as it was


def test_a_copy_on_this_build_s_release_that_is_not_whole_stops_before_any_upload(tmp_path):
    """A re-run of a build whose earlier run was cut off in an upload."""
    name = "x_0.0.post7_all.deb"
    gh = _with(FakeGh({"build-0.0.post7": {name}}), "build-0.0.post7", name, {"state": "open"})
    with pytest.raises(rel.ReleaseError) as e:
        rel.publish([_deb(tmp_path, name), _deb(tmp_path, "y_0.0.post7_all.deb")], "0.0.post7", COMMIT, gh=gh)
    message = str(e.value)
    assert f"release build-0.0.post7 carries an asset {name} that is not whole: state open, size 1, " in message
    assert LOOK.format(name=name, tag="build-0.0.post7") in message
    assert APT.format(tag="build-0.0.post7", name=name) in message  # apt reads this build's release too
    assert DELETE in message
    assert not gh.made("upload") and not gh.made("delete-asset")
    assert gh.names()["build-0.0.post7"] == {name}


def test_every_copy_that_is_not_whole_is_named_in_one_error(tmp_path):
    a, b = "a_0.0.post5_all.deb", "b_0.0.post5_all.deb"
    gh = FakeGh({"build-0.0.post5": {a}, "build-0.0.post6": {b}})
    _with(_with(gh, "build-0.0.post5", a, {"state": "starter"}), "build-0.0.post6", b, {"digest": None})
    with pytest.raises(rel.ReleaseError) as e:
        rel.publish([_deb(tmp_path, a), _deb(tmp_path, b)], "0.0.post7", COMMIT, gh=gh)
    message = str(e.value)
    assert f"release build-0.0.post5 carries an asset {a} that is not whole: state starter" in message
    assert (
        f"release build-0.0.post6 carries an asset {b} that is not whole: state uploaded, size 1, digest None"
        in message
    )


def test_a_broken_asset_of_a_name_this_run_does_not_publish_is_left_to_its_own_run(tmp_path):
    other = "other_1.0_all.deb"
    gh = _with(FakeGh({"build-0.0.post6": {other}}), "build-0.0.post6", other, {"state": "starter"})
    assert rel.publish([_deb(tmp_path, "x_0.0.post7_all.deb")], "0.0.post7", COMMIT, gh=gh) == ["x_0.0.post7_all.deb"]
    assert gh.releases["build-0.0.post6"][other]["state"] == "starter"


def test_a_broken_copy_that_appears_before_an_upload_stops_and_nothing_more_is_uploaded(tmp_path):
    gh = FakeGh({"build-0.0.post6": set()})
    a, b = _deb(tmp_path, "a_0.0.post7_all.deb"), _deb(tmp_path, "b_0.0.post5_all.deb")
    real = gh.__call__

    def other_run_leaves_a_broken_b(*args):
        if args[:2] == ("release", "upload") and args[3].endswith("a_0.0.post7_all.deb"):
            gh.releases["build-0.0.post6"]["b_0.0.post5_all.deb"] = {**whole(), "state": "open"}
        return real(*args)

    with pytest.raises(rel.ReleaseError) as e:
        rel.publish([a, b], "0.0.post7", COMMIT, gh=other_run_leaves_a_broken_b)
    assert "release build-0.0.post6 carries an asset b_0.0.post5_all.deb that is not whole: state open" in str(e.value)
    assert [c[3].rsplit("/", 1)[1] for c in gh.made("upload")] == ["a_0.0.post7_all.deb"]
    assert not gh.made("delete-asset")


def test_a_whole_copy_is_never_given_up_for_a_broken_one_on_an_older_release(tmp_path):
    """Before #551 the copy just uploaded was deleted whenever an older release listed the name, whole or not."""

    class BrokenElsewhere(FakeGh):  # the other run's copy on the older release is cut off mid-upload
        def _do(self, args):
            out = super()._do(args)
            if args[:2] == ("release", "upload") and "x_0.0.post5_all.deb" in self.releases["build-0.0.post6"]:
                self.releases["build-0.0.post6"]["x_0.0.post5_all.deb"]["state"] = "open"
            return out

    gh = BrokenElsewhere({"build-0.0.post6": set()}, elsewhere={"x_0.0.post5_all.deb": "build-0.0.post6"})
    with pytest.raises(rel.ReleaseError) as e:
        rel.publish([_deb(tmp_path, "x_0.0.post5_all.deb")], "0.0.post7", COMMIT, gh=gh)
    message = str(e.value)
    assert "release build-0.0.post6 carries an asset x_0.0.post5_all.deb that is not whole: state open" in message
    assert APT.format(tag="build-0.0.post6", name="x_0.0.post5_all.deb") in message
    assert not gh.made("delete-asset")
    assert gh.releases["build-0.0.post7"]["x_0.0.post5_all.deb"] == whole()  # ours, kept


@pytest.mark.parametrize("broken", NOT_WHOLE, ids=NOT_WHOLE_IDS)
def test_a_name_with_no_whole_copy_is_not_published(broken):
    """packaging/acorn-litepcie/plan.py builds what published() leaves out, so the publish then stops on the copy."""
    gh = FakeGh({"build-0.0.post6": {"x_0.0.post5_all.deb", "y_0.0.post5_all.deb"}})
    _with(gh, "build-0.0.post6", "x_0.0.post5_all.deb", broken)
    assert rel.published(gh) == {"y_0.0.post5_all.deb"}


@pytest.mark.parametrize("size", [True, -1, "1", None], ids=["bool", "negative", "text", "missing"])
def test_a_size_that_is_not_a_whole_number_above_0_is_not_whole(size):
    assert not rel.whole({**whole(), "size": size})
    assert rel.whole(whole())


def test_a_broken_copy_on_a_newer_release_is_not_called_older(tmp_path):
    """A re-run of an old build's publish after newer builds published (review of #552)."""
    name = "x_0.0.post5_all.deb"
    gh = _with(FakeGh({"build-0.0.post5": set(), "build-0.0.post6": {name}}), "build-0.0.post6", name, {"digest": None})
    with pytest.raises(rel.ReleaseError) as e:
        rel.publish([_deb(tmp_path, name)], "0.0.post5", COMMIT, gh=gh)
    message = str(e.value)
    assert APT.format(tag="build-0.0.post6", name=name) in message
    assert "older" not in message and "newer" not in message
    assert not gh.made("upload") and not gh.made("delete-asset")


def test_a_name_with_a_whole_copy_somewhere_is_published_even_beside_a_broken_one():
    """published() asks whether some release carries the file whole; a broken copy elsewhere does not undo that."""
    name = "x_0.0.post5_all.deb"
    gh = _with(
        FakeGh({"build-0.0.post5": {name}, "build-0.0.post6": {name}}), "build-0.0.post6", name, {"state": "open"}
    )
    assert rel.published(gh) == {name}
