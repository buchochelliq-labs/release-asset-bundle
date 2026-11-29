"""release.py estate: pins exact bytes, tags only reviewed trees, and never publishes
itself. Ported from buchochelliq-labs/intentumdiff-release's tests/test_orchestrate.py
(every case, every refusal); GitHub and the registries are faked."""

import copy
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import release as o  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "estate" / "release.json"
REPO = "buchochelliq-labs/intentumdiff-python"
SOURCE = "a" * 40
CORE = "c" * 40
TREE = "t" * 40
HEAD = "b" * 40
RUN = "https://github.com/buchochelliq-labs/intentumdiff-release/actions/runs/77"
WHEEL_TAG = {"ubuntu-latest": "manylinux_2_39_x86_64", "macos-latest": "macosx_11_0_arm64",
             "windows-latest": "win_amd64", "windows-11-arm": "win_arm64"}


def package(**overrides):
    base = {"name": "intentumdiff-python", "repo": REPO, "kind": "pypi-wheels",
            "distribution": "intentumdiff-python", "version": "0.0.3b2", "tag": "v0.0.3b2",
            "branch": "main", "rc_branch": "release/v0.0.3-rc", "workflow": "publish.yml", "pins": None}
    base.update(overrides)
    return base


def evidence(platform, *, source=SOURCE, core=CORE, profile="release", lie=False):
    wheel = f"dist/intentumdiff_python-0.0.3b2-py3-none-{WHEEL_TAG[platform]}.whl"
    payload = f"wheel for {platform}".encode()
    digest = hashlib.sha256(payload).hexdigest()
    recorded = "0" * 64 if lie else digest
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(wheel, payload)
        archive.writestr("evidence/wheels.sha256", f"# sums\n{recorded}  {wheel}\n")
        archive.writestr("evidence/python-tested-commit.txt", source + "\n")
        archive.writestr("evidence/core-commit.txt", core + "\n")
        archive.writestr("evidence/wheel-build-profile.txt", profile + "\n")
    return buffer.getvalue(), digest


def embedding_workflow(step=None):
    """A publish.yml that embeds the release-mode step, as the package repositories do."""
    body = step if step is not None else o.estate_step_text()
    run = "".join(("          " + line) if line.strip() else "\n" for line in body.splitlines(True))
    return ("jobs:\n  mode:\n    steps:\n      - name: Read the tag's Release-Orchestrator marker\n"
            "        id: mode\n        run: |\n" + run + "  promote:\n    steps: []\n")


class FakeGitHub:
    """Routes the handful of endpoints the estate commands read and write."""

    def __init__(self):
        self.routes = {}
        self.blobs = {}
        self.posts = []
        self.tags = {}
        self.run_status = "completed"
        self.run_conclusion = "success"

    def get(self, path):
        if path in self.routes:
            value = self.routes[path]
            if isinstance(value, Exception):
                raise value
            return copy.deepcopy(value)
        if "/git/ref/tags/" in path:
            name = path.rsplit("/", 1)[1]
            if name not in self.tags:
                raise o.EstateNotFound(path)
            return {"object": {"type": "tag", "sha": f"obj-{name}"}}
        if "/git/tags/obj-" in path:
            return self.tags[path.rsplit("obj-", 1)[1]]
        if "/actions/workflows/publish.yml/runs" in path:
            dispatched = [b for p, b in self.posts if p.endswith("/dispatches")]
            if not dispatched:
                return {"workflow_runs": []}
            return {"workflow_runs": [{"id": 900, "created_at": "2999-01-01T00:00:00Z",
                                       "display_title": f"Orchestrated release of v0.0.3b2 ({RUN})"}]}
        if path.endswith("/actions/runs/900"):
            return {"status": self.run_status, "conclusion": self.run_conclusion, "html_url": "u"}
        raise AssertionError(f"unexpected GET {path}")

    def post(self, path, body):
        self.posts.append((path, body))
        if path.endswith("/git/tags"):
            self.tags[body["tag"]] = {"message": body["message"], "object": {"sha": body["object"]}}
            return {"sha": f"obj-{body['tag']}"}
        return {}

    def download(self, path):
        return self.blobs[path]

    def raw(self, path):
        return embedding_workflow().encode()


def ci_run(gh, run_id=55, **run_overrides):
    run = {"name": "CI", "event": "push", "head_branch": "release/v0.0.3-rc", "status": "completed",
           "conclusion": "success", "head_sha": SOURCE, "run_attempt": 1}
    run.update(run_overrides)
    gh.routes[f"repos/{REPO}/actions/runs/{run_id}"] = run
    gh.routes[f"repos/{REPO}/actions/runs/{run_id}/jobs?per_page=100"] = {
        "jobs": [{"name": f"Python full suite ({p})", "conclusion": "success"} for p in WHEEL_TAG]}
    artifacts, digests = [], {}
    for index, platform in enumerate(WHEEL_TAG):
        blob, digest = evidence(platform)
        artifact_id = 1000 + index
        gh.blobs[f"repos/{REPO}/actions/artifacts/{artifact_id}/zip"] = blob
        artifacts.append({"id": artifact_id, "name": f"candidate-evidence-{platform}-1", "expired": False,
                          "digest": "sha256:" + hashlib.sha256(blob).hexdigest()})
        gh.routes[f"repos/{REPO}/actions/artifacts/{artifact_id}"] = {
            "name": f"candidate-evidence-{platform}-1", "expired": False,
            "workflow_run": {"id": run_id, "head_sha": SOURCE}}
        digests[platform] = digest
    gh.routes[f"repos/{REPO}/actions/runs/{run_id}/artifacts?per_page=100"] = {"artifacts": artifacts}
    return digests


def releasable(gh):
    ci_run(gh)
    pinned = package()
    pinned["pins"], _ = o.PypiWheels.pin(gh, pinned, 55)
    gh.routes[f"repos/{REPO}/commits/main"] = {"sha": HEAD}
    gh.routes[f"repos/{REPO}/git/commits/{HEAD}"] = {"tree": {"sha": TREE}}
    gh.routes[f"repos/{REPO}/git/commits/{SOURCE}"] = {"tree": {"sha": TREE}}
    return pinned


def never_published(url):
    return None


class EstatePin(unittest.TestCase):
    def test_pins_the_four_wheels_their_own_evidence_recorded(self):
        gh = FakeGitHub()
        digests = ci_run(gh)
        pins, notes = o.PypiWheels.pin(gh, package(), 55)
        self.assertEqual(pins["run_id"], 55)
        self.assertEqual(pins["source_sha"], SOURCE)
        self.assertEqual(pins["core_sha"], CORE)
        self.assertEqual({p: w["sha256"] for p, w in pins["wheels"].items()}, digests)
        self.assertEqual(len(notes), 5)

    def test_refuses_a_run_that_did_not_test_the_release_branch(self):
        for overrides in ({"head_branch": "main"}, {"event": "pull_request"}, {"conclusion": "failure"},
                          {"name": "Something else"}):
            gh = FakeGitHub()
            ci_run(gh, **overrides)
            with self.assertRaises(o.EstateError):
                o.PypiWheels.pin(gh, package(), 55)

    def test_refuses_a_wheel_whose_evidence_records_another_hash(self):
        gh = FakeGitHub()
        ci_run(gh)
        blob, _ = evidence("macos-latest", lie=True)
        gh.blobs[f"repos/{REPO}/actions/artifacts/1001/zip"] = blob
        listing = gh.routes[f"repos/{REPO}/actions/runs/55/artifacts?per_page=100"]
        listing["artifacts"][1]["digest"] = "sha256:" + hashlib.sha256(blob).hexdigest()
        with self.assertRaisesRegex(o.EstateError, "evidence recorded"):
            o.PypiWheels.pin(gh, package(), 55)

    def test_refuses_an_archive_that_is_not_the_bytes_github_recorded(self):
        gh = FakeGitHub()
        ci_run(gh)
        gh.routes[f"repos/{REPO}/actions/runs/55/artifacts?per_page=100"]["artifacts"][0]["digest"] = "sha256:" + "0" * 64
        with self.assertRaisesRegex(o.EstateError, "recorded digest"):
            o.PypiWheels.pin(gh, package(), 55)

    def test_refuses_platforms_built_from_different_cores(self):
        gh = FakeGitHub()
        ci_run(gh)
        blob, _ = evidence("windows-11-arm", core="d" * 40)
        gh.blobs[f"repos/{REPO}/actions/artifacts/1003/zip"] = blob
        gh.routes[f"repos/{REPO}/actions/runs/55/artifacts?per_page=100"]["artifacts"][3]["digest"] = (
            "sha256:" + hashlib.sha256(blob).hexdigest())
        with self.assertRaisesRegex(o.EstateError, "different core"):
            o.PypiWheels.pin(gh, package(), 55)


class EstateRelease(unittest.TestCase):
    def run_release(self, gh, pinned, dry_run=False, fetch=never_published):
        said = []
        o.estate_release_package(gh, pinned, RUN, dry_run, said.append, sleep=lambda s: None, fetch=fetch)
        return said

    def test_tags_annotated_then_dispatches_publish_with_every_pin_as_an_input(self):
        gh = FakeGitHub()
        pinned = releasable(gh)
        served = []

        def pypi(url):
            served.append(url)
            if len(served) == 1:
                return None
            return {"urls": [{"packagetype": "bdist_wheel", "digests": {"sha256": w["sha256"]}}
                             for w in pinned["pins"]["wheels"].values()]}

        said = self.run_release(gh, pinned, fetch=pypi)
        paths = [p for p, _ in gh.posts]
        self.assertEqual(paths, [f"repos/{REPO}/git/tags", f"repos/{REPO}/git/refs",
                                 f"repos/{REPO}/actions/workflows/publish.yml/dispatches"])
        tag = gh.posts[0][1]
        self.assertEqual((tag["tag"], tag["object"], tag["type"]), ("v0.0.3b2", HEAD, "commit"))
        self.assertIn(f"\nRelease-Orchestrator: {RUN}\n", tag["message"])
        dispatch = gh.posts[2][1]
        self.assertEqual(dispatch["ref"], "v0.0.3b2")
        inputs = dispatch["inputs"]
        self.assertEqual(inputs["dry_run"], "false")
        self.assertEqual(inputs["orchestrator_run"], RUN)
        self.assertEqual(inputs["candidate_run_id"], "55")
        self.assertEqual(inputs["candidate_source_sha"], SOURCE)
        self.assertEqual(inputs["candidate_core_sha"], CORE)
        self.assertEqual(json.loads(inputs["candidate_wheels_json"]), pinned["pins"]["wheels"])
        self.assertTrue(set(o.PypiWheels.required_inputs) <= set(inputs))
        self.assertIn("published", said[-1])

    def test_a_rehearsal_tags_nothing_and_runs_on_the_branch(self):
        gh = FakeGitHub()
        pinned = releasable(gh)
        said = self.run_release(gh, pinned, dry_run=True)
        self.assertEqual([p for p, _ in gh.posts], [f"repos/{REPO}/actions/workflows/publish.yml/dispatches"])
        self.assertEqual(gh.posts[0][1]["ref"], "main")
        self.assertEqual(gh.posts[0][1]["inputs"]["dry_run"], "true")
        self.assertIn("rehearsal passed", said[-1])

    def test_refuses_a_branch_whose_tree_is_not_the_reviewed_one(self):
        gh = FakeGitHub()
        pinned = releasable(gh)
        gh.routes[f"repos/{REPO}/git/commits/{HEAD}"] = {"tree": {"sha": "f" * 40}}
        with self.assertRaisesRegex(o.EstateError, "reviewed tree"):
            self.run_release(gh, pinned)
        self.assertEqual(gh.posts, [])

    def test_leaves_a_repo_release_tag_to_its_own_tag_push(self):
        gh = FakeGitHub()
        pinned = releasable(gh)
        gh.tags["v0.0.3b2"] = {"message": "v0.0.3b2\n", "object": {"sha": HEAD}}
        with self.assertRaisesRegex(o.EstateError, "repo release"):
            self.run_release(gh, pinned)
        self.assertEqual(gh.posts, [])

    def test_resumes_on_its_own_tag_without_retagging(self):
        gh = FakeGitHub()
        pinned = releasable(gh)
        gh.tags["v0.0.3b2"] = {"message": o.estate_tag_message(pinned, RUN), "object": {"sha": HEAD}}
        self.run_release(gh, pinned, dry_run=True)
        self.assertEqual([p for p, _ in gh.posts], [f"repos/{REPO}/actions/workflows/publish.yml/dispatches"])
        self.assertEqual(gh.posts[0][1]["ref"], "v0.0.3b2")

    def test_skips_a_version_the_registry_already_serves_with_the_pinned_bytes(self):
        gh = FakeGitHub()
        pinned = releasable(gh)
        served = {"urls": [{"packagetype": "bdist_wheel", "digests": {"sha256": w["sha256"]}}
                           for w in pinned["pins"]["wheels"].values()]}
        said = self.run_release(gh, pinned, fetch=lambda url: served)
        self.assertEqual(gh.posts, [])
        self.assertIn("already published", said[0])

    def test_refuses_when_the_registry_serves_other_bytes(self):
        gh = FakeGitHub()
        pinned = releasable(gh)
        other = {"urls": [{"packagetype": "bdist_wheel", "digests": {"sha256": "9" * 64}}]}
        with self.assertRaisesRegex(o.EstateError, "different wheels"):
            self.run_release(gh, pinned, fetch=lambda url: other)

    def test_a_failed_publish_run_stops_the_release(self):
        gh = FakeGitHub()
        pinned = releasable(gh)
        gh.run_conclusion = "failure"
        with self.assertRaisesRegex(o.EstateError, "ended failure"):
            self.run_release(gh, pinned)

    def test_refuses_a_package_without_the_release_mode_step(self):
        gh = FakeGitHub()
        pinned = releasable(gh)
        gh.raw = lambda path: b"jobs: {}\n"
        with self.assertRaisesRegex(o.EstateError, "intentumdiff-release-contract"):
            self.run_release(gh, pinned)

    def test_refuses_a_package_whose_release_mode_step_drifted(self):
        gh = FakeGitHub()
        pinned = releasable(gh)
        gh.raw = lambda path: embedding_workflow(o.estate_step_text() + "echo extra\n").encode()
        with self.assertRaisesRegex(o.EstateError, "differs"):
            self.run_release(gh, pinned)

    def test_refuses_an_expired_pin(self):
        gh = FakeGitHub()
        pinned = releasable(gh)
        gh.routes[f"repos/{REPO}/actions/artifacts/1002"]["expired"] = True
        with self.assertRaisesRegex(o.EstateError, "expired"):
            self.run_release(gh, pinned)


class EstateManifest(unittest.TestCase):
    def test_the_committed_manifest_is_valid(self):
        # intentumdiff-release's release.json as it shipped 0.0.3b2.
        o.estate_load(FIXTURE)

    def test_a_vsix_package_must_name_its_open_vsx_listing(self):
        # Otherwise a release would tag and publish, then never confirm and stop the estate.
        for listing in (None, "", "no-slash", "../x"):
            data = {"release": "x", "packages": [vscode_package(open_vsx=listing)]}
            with self.assertRaisesRegex(o.EstateError, "open_vsx"):
                o.estate_check(data)
        o.estate_check({"release": "x", "packages": [vscode_package()]})

    def test_rejects_a_tag_that_is_not_the_version(self):
        data = {"release": "x", "packages": [package(tag="v9.9.9")]}
        with self.assertRaisesRegex(o.EstateError, "tag must be"):
            o.estate_check(data)

    def test_rejects_repositories_outside_the_estate(self):
        data = {"release": "x", "packages": [package(repo="someone/else")]}
        with self.assertRaisesRegex(o.EstateError, "buchochelliq-labs"):
            o.estate_check(data)

    def test_release_requires_a_run_of_this_repository(self):
        with mock.patch.object(o, "EstateGitHub", FakeGitHub), \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            self.assertEqual(o.main(["estate", "release", "--manifest", str(FIXTURE),
                                     "--orchestrator-run", "https://example.com/x"]), 1)
        self.assertIn("must be a run URL of buchochelliq-labs/intentumdiff-release", err.getvalue())

    def test_the_step_reads_the_trailer_this_program_writes(self):
        text = o.estate_step_text()
        self.assertIn(o.ESTATE_CONTRACT, text)
        self.assertIn("buchochelliq-labs/intentumdiff-release/actions/runs", text)
        self.assertRegex(o.estate_tag_message(package(), RUN), o.ESTATE_TRAILER)
        self.assertEqual(o.estate_workflow_step(embedding_workflow()), text)


VSCODE = "buchochelliq-labs/intentumdiff-vscode"


def vscode_package(**overrides):
    base = {"name": "intentumdiff-vscode", "repo": VSCODE, "kind": "vsix", "version": "0.0.4", "tag": "v0.0.4",
            "branch": "main", "rc_branch": "release/v0.0.3-rc", "workflow": "publish.yml",
            "open_vsx": "buchochelliq-labs/intentumdiff", "pins": None}
    base.update(overrides)
    return base


def zipped(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def acceptance_run(gh, *, media_overrides=None, run_id=66):
    vsix = b"the reviewed vsix"
    vsix_sha = hashlib.sha256(vsix).hexdigest()
    png = b"\x89PNG fake surface"
    manifest = {"schema_version": 2, "generated_by": "scripts/build_release_media.py", "status": "captured",
                "extension_version": "0.0.4", "commit": SOURCE, "vsix_sha256": vsix_sha, "workflow_run": run_id,
                "screenshots": [{"surface": "review", "screenshot_path": "intentumdiff-vscode-review.png",
                                 "sha256": hashlib.sha256(png).hexdigest()}]}
    manifest.update(media_overrides or {})
    blobs = {2001: zipped({"intentumdiff-0.0.4.vsix": vsix, "candidate-vsix.sha256": b"x"}),
             2002: zipped({"manifest.json": json.dumps(manifest).encode(), "intentumdiff-vscode-review.png": png})}
    gh.routes[f"repos/{VSCODE}/actions/runs/{run_id}"] = {
        "id": run_id, "name": "Packaged extension real-runtime acceptance", "event": "push",
        "head_branch": "release/v0.0.3-rc", "status": "completed", "conclusion": "success", "head_sha": SOURCE}
    gh.routes[f"repos/{VSCODE}/actions/runs/{run_id}/jobs?per_page=100"] = {
        "jobs": [{"name": "acceptance", "conclusion": "success"}]}
    artifacts = []
    for artifact_id, name in ((2001, "rc-candidate-vsix"), (2002, "rc-release-media")):
        gh.blobs[f"repos/{VSCODE}/actions/artifacts/{artifact_id}/zip"] = blobs[artifact_id]
        artifacts.append({"id": artifact_id, "name": name, "expired": False,
                          "digest": "sha256:" + hashlib.sha256(blobs[artifact_id]).hexdigest()})
    gh.routes[f"repos/{VSCODE}/actions/runs/{run_id}/artifacts?per_page=100"] = {"artifacts": artifacts}
    return vsix_sha


class EstateVsixPin(unittest.TestCase):
    def test_pins_the_vsix_and_the_release_media_from_the_same_run(self):
        gh = FakeGitHub()
        vsix_sha = acceptance_run(gh)
        pins, notes = o.Vsix.pin(gh, vscode_package(), 66)
        self.assertEqual((pins["artifact_id"], pins["sha256"], pins["source_sha"]), (2001, vsix_sha, SOURCE))
        self.assertEqual(pins["media_artifact_id"], 2002)
        self.assertRegex(pins["media_sha256"], "^[0-9a-f]{64}$")
        self.assertIn("release media", notes[-1])
        inputs = o.Vsix.inputs({**vscode_package(), "pins": pins})
        self.assertTrue(set(o.Vsix.required_inputs) <= set(inputs))
        self.assertEqual(inputs["candidate_media_artifact_id"], "2002")

    def test_refuses_media_that_does_not_match_the_candidate(self):
        for overrides, message in (({"commit": "f" * 40}, "another commit"), ({"vsix_sha256": "0" * 64}, "another VSIX"),
                                   ({"extension_version": "0.0.3"}, "another version"), ({"workflow_run": 1}, "another run"),
                                   ({"status": "approved"}, "build_release_media")):
            gh = FakeGitHub()
            acceptance_run(gh, media_overrides=overrides)
            with self.assertRaisesRegex(o.EstateError, message):
                o.Vsix.pin(gh, vscode_package(), 66)

    def test_refuses_media_whose_images_differ_from_its_manifest(self):
        gh = FakeGitHub()
        acceptance_run(gh, media_overrides={"screenshots": [{"screenshot_path": "intentumdiff-vscode-review.png",
                                                             "sha256": "0" * 64}]})
        with self.assertRaisesRegex(o.EstateError, "differs from its manifest"):
            o.Vsix.pin(gh, vscode_package(), 66)

    def test_a_vsix_pin_without_media_is_invalid(self):
        pins = {"run_id": 1, "artifact_id": 2, "sha256": "a" * 64, "source_sha": SOURCE}
        with self.assertRaisesRegex(o.EstateError, "media_artifact_id"):
            o.Vsix.check_pins("intentumdiff-vscode", pins)


@unittest.skipIf(shutil.which("bash") is None, "bash runs the release-mode step")
class EstateReleaseModeStep(unittest.TestCase):
    """estate/release_mode_step.sh, the only release logic a package repository carries."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "bin").mkdir()
        gh = self.tmp / "bin" / "gh"
        gh.write_text("""#!/bin/bash
case "$2" in
  */git/ref/tags/*) case "$TAGKIND" in light) echo "commit abc";; *) echo "tag obj1";; esac;;
  */git/tags/obj1) case "$TAGKIND" in
    ours) printf 'x\\n\\nRelease-Orchestrator: https://github.com/buchochelliq-labs/intentumdiff-release/actions/runs/9\\n';;
    foreign) printf 'Release-Orchestrator: https://github.com/someone/else/actions/runs/1\\n';; esac;;
esac
""")
        gh.chmod(0o755)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def mode(self, **env):
        full = {"PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}", "GITHUB_OUTPUT": str(self.tmp / "out"),
                "GITHUB_STEP_SUMMARY": str(self.tmp / "summary"), "REPOSITORY": "o/r",
                "REF": "refs/tags/v1.0.0", "REF_NAME": "v1.0.0", **env}
        result = subprocess.run(["bash", str(o.ESTATE_STEP)], env=full, capture_output=True, text=True)
        if result.returncode != 0:
            return "error"
        return re.search(r"release mode: (\S+)", result.stdout).group(1)

    def test_every_mode_and_refusal(self):
        dispatch = {"EVENT_NAME": "workflow_dispatch"}
        cases = {
            "repo": self.mode(EVENT_NAME="push", TAGKIND="light"),
            "deferred": self.mode(EVENT_NAME="push", TAGKIND="ours"),
            "none": self.mode(EVENT_NAME="push", TAGKIND="light", REF="refs/heads/main", REF_NAME="main"),
            "orchestrated": self.mode(**dispatch, TAGKIND="ours", DRY_RUN="false", ORCHESTRATOR_RUN=RUN),
            "orchestrated-dry-run": self.mode(**dispatch, TAGKIND="light", DRY_RUN="true", ORCHESTRATOR_RUN=RUN,
                                              REF="refs/heads/main", REF_NAME="main"),
            "rehearsal": self.mode(**dispatch, TAGKIND="light", DRY_RUN="false"),
        }
        self.assertEqual(cases, {k: k for k in cases})
        self.assertEqual(self.mode(**dispatch, TAGKIND="light", DRY_RUN="false", DISPATCH_PUBLISHES_FROM_TAG="true"), "repo")
        self.assertEqual(self.mode(**dispatch, TAGKIND="light", DRY_RUN="true", DISPATCH_PUBLISHES_FROM_TAG="true"), "rehearsal")
        self.assertEqual(self.mode(EVENT_NAME="pull_request", TAGKIND="light", REF="refs/pull/1/merge",
                                   REF_NAME="1/merge"), "none")

    def test_refusals(self):
        dispatch = {"EVENT_NAME": "workflow_dispatch", "DRY_RUN": "false"}
        for env in ({"EVENT_NAME": "push", "TAGKIND": "foreign"},
                    {**dispatch, "TAGKIND": "light", "ORCHESTRATOR_RUN": RUN},
                    {**dispatch, "TAGKIND": "ours", "ORCHESTRATOR_RUN": "https://github.com/someone/else/actions/runs/1"},
                    {**dispatch, "TAGKIND": "light", "ORCHESTRATOR_RUN": RUN, "REF": "refs/heads/main", "REF_NAME": "main"}):
            self.assertEqual(self.mode(**env), "error", env)


# What rab adds around the port: the commands, writing the step, installing it.


class EstateCommands(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.base = Path(self.dir.name)

    def tearDown(self):
        self.dir.cleanup()

    def main(self, *argv, gh=None):
        with mock.patch.object(o, "EstateGitHub", lambda: gh or FakeGitHub()), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out, \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err, \
                mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(self.base / "summary")}):
            status = o.main(list(argv))
        return status, out.getvalue(), err.getvalue()

    def test_check_and_repositories_read_the_manifest(self):
        status, out, _ = self.main("estate", "check", "--manifest", str(FIXTURE))
        self.assertEqual((status, out), (0, "release.json is valid: 0.0.3b2, 1 package(s)\n"))
        status, out, _ = self.main("estate", "repositories", "--manifest", str(FIXTURE))
        self.assertEqual((status, out), (0, "intentumdiff-python\n"))

    def test_pin_writes_the_pins_into_the_manifest(self):
        gh = FakeGitHub()
        digests = ci_run(gh)
        manifest = self.base / "release.json"
        manifest.write_text(json.dumps({"release": "0.0.3b2", "packages": [package()]}, indent=2) + "\n")
        status, out, _ = self.main("estate", "pin", "intentumdiff-python", "--run", "55", "--dry-run",
                                   "--manifest", str(manifest), gh=gh)
        self.assertEqual(status, 0)
        self.assertIsNone(json.loads(manifest.read_text())["packages"][0]["pins"], "a dry run writes nothing")
        status, out, _ = self.main("estate", "pin", "intentumdiff-python", "--run", "55",
                                   "--manifest", str(manifest), gh=gh)
        self.assertEqual(status, 0)
        pins = json.loads(manifest.read_text())["packages"][0]["pins"]
        self.assertEqual({p: w["sha256"] for p, w in pins["wheels"].items()}, digests)
        self.assertIn("wrote release.json", out)

    def test_a_refusal_ends_the_job_summary(self):
        manifest = self.base / "release.json"
        manifest.write_text(json.dumps({"release": "0.0.3b2", "packages": [package()]}))
        status, _, err = self.main("estate", "plan", "--manifest", str(manifest))
        self.assertEqual(status, 0, err)
        status, _, err = self.main("estate", "release", "--manifest", str(manifest), "--orchestrator-run", RUN)
        self.assertEqual(status, 1)
        self.assertIn("error: nothing is pinned", err)
        self.assertIn("**Refused:** nothing is pinned", (self.base / "summary").read_text())

    def test_the_vsix_pin_points_the_reviewer_at_the_images(self):
        gh = FakeGitHub()
        acceptance_run(gh)
        _, notes = o.Vsix.pin(gh, vscode_package(), 66)
        self.assertIn(f"https://github.com/{VSCODE}/actions/runs/66/artifacts/2002", notes[-1])
        self.assertIn("look at every image", notes[-1])

    def test_step_prints_the_canonical_step(self):
        status, out, _ = self.main("estate", "step")
        self.assertEqual((status, out), (0, o.ESTATE_STEP.read_text()))

    def test_step_writes_the_step_into_a_workflow(self):
        workflow = self.base / "publish.yml"
        drifted = embedding_workflow("set -e\n# intentumdiff-release-contract: 1\necho old\n\necho older\n")
        workflow.write_text("# intentumdiff-release-contract: 1\n" + drifted)
        status, out, err = self.main("estate", "step", "--workflow", str(workflow))
        self.assertEqual(status, 0, err)
        self.assertIn("wrote rab's release-mode step", out)
        written = workflow.read_text()
        self.assertEqual(written, "# intentumdiff-release-contract: 1\n" + embedding_workflow())
        self.assertEqual(o.estate_workflow_step(written), o.estate_step_text())
        gh = FakeGitHub()
        pinned = releasable(gh)
        gh.raw = lambda path: written.encode()
        o.estate_plan_package(gh, pinned)
        status, out, _ = self.main("estate", "step", "--workflow", str(workflow))
        self.assertIn("already rab's", out)
        self.assertEqual(workflow.read_text(), written)

    def test_step_never_takes_another_steps_run_block(self):
        # The named step uses an action (no run block); the next step's commands must
        # not be mistaken for it, read back, or overwritten.
        workflow = self.base / "publish.yml"
        original = ("# intentumdiff-release-contract: 1\njobs:\n  mode:\n    steps:\n"
                    "      - name: Read the tag's Release-Orchestrator marker\n        uses: some/action@v1\n"
                    "      - name: Publish\n        run: |\n          npx vsce publish\n")
        workflow.write_text(original)
        with self.assertRaisesRegex(o.EstateError, "no run block"):
            o.estate_workflow_step(original)
        status, _, err = self.main("estate", "step", "--workflow", str(workflow))
        self.assertEqual(status, 1)
        self.assertIn("no run block", err)
        self.assertEqual(workflow.read_text(), original)

    def test_step_refuses_a_workflow_without_a_place_for_it(self):
        workflow = self.base / "publish.yml"
        workflow.write_text("jobs: {}\n")
        status, _, err = self.main("estate", "step", "--workflow", str(workflow))
        self.assertEqual(status, 1)
        self.assertIn("intentumdiff-release-contract: 1", err)
        workflow.write_text("# intentumdiff-release-contract: 1\njobs: {}\n")
        status, _, err = self.main("estate", "step", "--workflow", str(workflow))
        self.assertEqual(status, 1)
        self.assertIn("no release-mode step", err)

    def test_install_ships_the_step(self):
        self.assertEqual(o.kit_files()[".github/rab/estate/release_mode_step.sh"], o.ESTATE_STEP)
        repo = self.base / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
        with mock.patch("sys.stdout", new_callable=io.StringIO):
            o.install(repo)
        self.assertEqual((repo / ".github/rab/estate/release_mode_step.sh").read_text(), o.estate_step_text())
        self.assertEqual(o.vendored(repo), [])


class EstateTransport(unittest.TestCase):
    """EstateGitHub: rab's token, JSON in and out, 404 apart, archives fetched without the token."""

    class Response(io.BytesIO):
        def __init__(self, status, body=b"", headers=None):
            super().__init__(body)
            self.status, self.headers = status, headers or {}

    def opener(self, answers, seen):
        test = self

        class Opener:
            def open(self, request, timeout=None):
                seen.append(request)
                status, body, headers = answers.pop(0)
                if status >= 300:
                    raise o.HTTPError(request.full_url, status, "x", headers, io.BytesIO(body))
                return test.Response(status, body, headers)
        return lambda *handlers: Opener()

    def test_requests_carry_the_token_and_json(self):
        seen = []
        answers = [(200, b'{"sha": "x"}', {}), (201, b'{"sha": "t"}', {}), (204, b"", {}),
                   (404, b'{"message": "Not Found"}', {}), (422, b'{"message": "Reference already exists"}', {})]
        with mock.patch.dict(os.environ, {"GH_TOKEN": "secret"}), \
                mock.patch.object(o, "build_opener", self.opener(answers, seen)):
            gh = o.EstateGitHub()
            self.assertEqual(gh.get("repos/o/r/commits/main"), {"sha": "x"})
            self.assertEqual(gh.post("repos/o/r/git/tags", {"tag": "v1"}), {"sha": "t"})
            self.assertEqual(gh.post("repos/o/r/actions/workflows/p.yml/dispatches", {"ref": "v1"}), {})
            with self.assertRaises(o.EstateNotFound):
                gh.get("repos/o/r/git/ref/tags/v1")
            with self.assertRaisesRegex(o.EstateError, "HTTP 422 Reference already exists"):
                gh.post("repos/o/r/git/refs", {})
        self.assertEqual(seen[0].full_url, "https://api.github.com/repos/o/r/commits/main")
        self.assertEqual(seen[0].get_header("Authorization"), "Bearer secret")
        self.assertEqual((seen[1].get_method(), json.loads(seen[1].data)), ("POST", {"tag": "v1"}))

    def test_an_archive_is_fetched_from_its_signed_url(self):
        seen, fetched = [], []
        answers = [(302, b"", {"Location": "https://signed.example/a.zip"})]
        with mock.patch.dict(os.environ, {"GH_TOKEN": "secret"}), \
                mock.patch.object(o, "build_opener", self.opener(answers, seen)), \
                mock.patch.object(o, "download", lambda url: fetched.append(url) or b"zip"):
            self.assertEqual(o.EstateGitHub().download("repos/o/r/actions/artifacts/1/zip"), b"zip")
        self.assertEqual(fetched, ["https://signed.example/a.zip"])

    def test_no_token_is_a_refusal(self):
        with mock.patch.dict(os.environ, {"GH_TOKEN": "", "GITHUB_TOKEN": ""}), \
                mock.patch.object(o, "gh_token", lambda: ""):
            with self.assertRaisesRegex(o.EstateError, "gh auth login"):
                o.EstateGitHub().get("repos/o/r")


if __name__ == "__main__":
    unittest.main()
