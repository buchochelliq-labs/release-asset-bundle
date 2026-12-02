"""Dependabot and the installed copy: `install` keeps Dependabot off
.github/rab/, `check` warns when a configuration would scan it, and `status`
says when the copy is behind rab's latest release (GitHub is faked, from
recorded responses in fixtures/github/)."""

import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from urllib.error import URLError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import release  # noqa: E402

KIT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "github"

EXISTING = """\
# Our dependencies. Reviewed weekly.
version: 2
updates:
  # Rust crates
  - package-ecosystem: cargo
    directory: "/"
    schedule:
      interval: weekly
  - package-ecosystem: "github-actions"   # workflows
    directories:
      - "/"
      - "/.github/rab/gate"   # added by hand once
    schedule: {interval: weekly}
    exclude-paths:
      - "vendor/**"   # theirs
  - package-ecosystem: pip
    directory: "/"
    exclude-paths: ["docs/**"]
    schedule:
      interval: daily
  - {package-ecosystem: docker, directory: "/", schedule: {interval: weekly}}
"""


def sh(cwd, *args):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True)


def entries(text):
    import yaml
    return {u["package-ecosystem"]: u for u in yaml.safe_load(text)["updates"]}


class ExcludeVendored(unittest.TestCase):
    """The edit itself: minimal, comment-preserving and idempotent."""

    def test_an_existing_file_keeps_its_comments_and_other_entries(self):
        edited, changes = release.exclude_vendored(EXISTING)
        found = entries(edited)
        self.assertEqual(found["github-actions"]["exclude-paths"],
                         ["vendor/**", ".github/rab/**", ".github/workflows/rab-build.yml"])
        self.assertEqual(found["github-actions"]["directories"], ["/"])
        self.assertEqual(found["pip"]["exclude-paths"], ["docs/**", ".github/rab/**"])
        # Ecosystems that read nothing rab installs are left exactly as they were.
        self.assertNotIn("exclude-paths", found["cargo"])
        self.assertNotIn("exclude-paths", found["docker"])
        for kept in ["# Our dependencies. Reviewed weekly.", "# Rust crates", '"github-actions"   # workflows',
                     '"vendor/**"   # theirs', "  - {package-ecosystem: docker, directory: \"/\", schedule: {interval: weekly}}",
                     "    schedule: {interval: weekly}"]:
            self.assertIn(kept, edited)
        self.assertNotIn("/.github/rab/gate", edited)
        # Only lines were added, besides the flow list and the dropped directory.
        removed = set(EXISTING.splitlines()) - set(edited.splitlines())
        self.assertEqual(removed, {'      - "/.github/rab/gate"   # added by hand once',
                                   '    exclude-paths: ["docs/**"]'})
        self.assertEqual(len(changes), 3, changes)
        self.assertEqual(release.dependabot_problems(edited), [])

    def test_already_excluded_is_left_alone(self):
        edited, _ = release.exclude_vendored(EXISTING)
        again, changes = release.exclude_vendored(edited)
        self.assertEqual(again, edited)
        self.assertEqual(changes, [])

    def test_an_entry_without_exclude_paths_gets_one_after_its_ecosystem(self):
        text = ("version: 2\nupdates:\n- package-ecosystem: github-actions\n  directory: /\n"
                "  schedule:\n    interval: weekly\n")
        edited, changes = release.exclude_vendored(text)
        self.assertEqual(edited.splitlines()[3:7], [
            f"  exclude-paths:  {release.DEPENDABOT_COMMENT}",
            '    - ".github/rab/**"', '    - ".github/workflows/rab-build.yml"', "  directory: /"])
        self.assertEqual(entries(edited)["github-actions"]["schedule"], {"interval": "weekly"})
        self.assertEqual(release.exclude_vendored(edited)[0], edited)

    def test_unsupported_ecosystems_and_flow_style_entries(self):
        # Ecosystems that cannot read the copy (cargo, docker, gomod...) are not
        # touched; a pip entry in flow style cannot take a new line, so it is
        # reported for a hand edit, and `check` keeps warning about it.
        text = ("version: 2\nupdates:\n  - {package-ecosystem: pip, directory: /, schedule: {interval: weekly}}\n"
                "  - package-ecosystem: docker\n    directory: /\n    schedule:\n      interval: weekly\n")
        edited, changes = release.exclude_vendored(text)
        self.assertEqual(edited, text)
        self.assertEqual(len(changes), 1)
        self.assertIn("left updates[0] (pip) alone: it is written in flow style", changes[0])
        problems = release.dependabot_problems(edited)
        self.assertEqual(len(problems), 1)
        self.assertIn("updates[0] (pip) would scan the installed copy", problems[0])

    def test_a_directory_that_is_the_copy_cannot_be_excluded_and_is_reported(self):
        text = ("version: 2\nupdates:\n  - package-ecosystem: pip\n    directory: /.github/rab/publish-pypi\n"
                "    schedule:\n      interval: weekly\n")
        edited, _ = release.exclude_vendored(text)
        problems = release.dependabot_problems(edited)
        self.assertEqual(len(problems), 1)
        self.assertIn("lists /.github/rab/publish-pypi, inside the installed copy: remove it", problems[0])

    def test_patterns_also_relative_to_the_entry_s_directory(self):
        # GitHub's options reference reads exclude-paths relative to the
        # entry's directory, its changelog relative to the root: write both.
        text = ("version: 2\nupdates:\n  - package-ecosystem: pip\n    directory: /.github\n"
                "    schedule:\n      interval: weekly\n"
                "  - package-ecosystem: github-actions\n    directories: [\"/\", \"/.github/\", \"/docs\"]\n"
                "    schedule:\n      interval: weekly\n")
        edited, _ = release.exclude_vendored(text)
        updates = __import__("yaml").safe_load(edited)["updates"]
        self.assertEqual(updates[0]["exclude-paths"], [".github/rab/**", "rab/**"])
        self.assertEqual(updates[1]["exclude-paths"], [".github/rab/**", ".github/workflows/rab-build.yml",
                                                       "rab/**", "workflows/rab-build.yml"])
        self.assertEqual(release.dependabot_problems(edited), [])
        # An entry with only the root-relative patterns is still warned about.
        problems = release.dependabot_problems(text.replace("    directory: /.github\n",
                                                            "    directory: /.github\n    exclude-paths: [\".github/rab/**\"]\n"))
        self.assertIn("updates[0] (pip) would scan the installed copy: add rab/**", problems[0])

    def test_a_directories_glob_into_the_copy_is_reported(self):
        text = ("version: 2\nupdates:\n  - package-ecosystem: github-actions\n    directories:\n      - \"/**\"\n"
                "    schedule:\n      interval: weekly\n")
        edited, _ = release.exclude_vendored(text)
        problems = release.dependabot_problems(edited)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("has the directories glob /**, which reaches into .github/rab/", problems[0])
        for harmless in ["/*", "/packages/*", "/.github/workflows/**"]:
            self.assertFalse(release._globs_into_copy(harmless), harmless)
        for reaching in ["/**", "/.github/**", "/.github/*/gate", "/.github/rab/*"]:
            self.assertTrue(release._globs_into_copy(reaching), reaching)

    def test_anchors_and_aliases_are_left_alone(self):
        text = ("version: 2\nupdates:\n"
                "  - package-ecosystem: pip\n    directory: /\n    exclude-paths: &excluded [\"vendor/**\"]\n"
                "  - package-ecosystem: github-actions\n    directory: /\n    exclude-paths: *excluded\n"
                "  - package-ecosystem: docker\n    directory: /\n    exclude-paths: *excluded\n")
        edited, changes = release.exclude_vendored(text)
        self.assertEqual(edited, text)
        self.assertEqual([c.split(":")[0] for c in changes],
                         ["left updates[0] (pip) alone", "left updates[1] (github-actions) alone"])
        self.assertIn("YAML anchor or alias", changes[1])

    def test_an_edit_that_would_break_the_yaml_is_not_made(self):
        # A sequence anchored on its own line: appending is fine, the result still parses.
        text = ("version: 2\nupdates:\n  - package-ecosystem: pip\n    directory: /\n    exclude-paths:\n"
                "      - &v vendor/**\n  - package-ecosystem: npm\n    directory: /\n    exclude-paths: [*v]\n")
        edited, _ = release.exclude_vendored(text)
        self.assertEqual(__import__("yaml").safe_load(edited)["updates"][0]["exclude-paths"],
                         ["vendor/**", ".github/rab/**"])
        with mock.patch.object(release, "dependabot_updates", side_effect=lambda t: [
                (0, "pip", __import__("yaml").compose("package-ecosystem: pip\nexclude-paths: [a]\n"))]):
            broken, changes = release.exclude_vendored("package-ecosystem: pip\nexclude-paths: [a]\nx: {\n")
        self.assertEqual(broken, "package-ecosystem: pip\nexclude-paths: [a]\nx: {\n")
        self.assertIn("would not be valid YAML", changes[0])

    def test_npm_entries_exclude_the_copy_too(self):
        # deploy-site's package.json and lockfile are in the copy: npm would update them.
        text = "version: 2\nupdates:\n  - package-ecosystem: npm\n    directory: /\n    schedule:\n      interval: weekly\n"
        edited, changes = release.exclude_vendored(text)
        self.assertEqual(entries(edited)["npm"]["exclude-paths"], [".github/rab/**"])
        self.assertEqual(changes, ["updates[0] (npm): exclude-paths += .github/rab/**"])
        self.assertIn("updates[0] (npm) would scan the installed copy", release.dependabot_problems(text)[0])

    def test_a_file_without_a_final_newline(self):
        text = "version: 2\nupdates:\n  - package-ecosystem: pip\n    directory: /\n    exclude-paths:\n      - a/**"
        edited, _ = release.exclude_vendored(text)
        self.assertEqual(entries(edited)["pip"]["exclude-paths"], ["a/**", ".github/rab/**"])


class InstallDependabot(unittest.TestCase):
    def setUp(self):
        release._warned.clear()
        self.dir = tempfile.TemporaryDirectory()
        self.repo = Path(self.dir.name) / "repo"
        self.repo.mkdir()
        sh(self.repo, "git", "init", "-q", "-b", "main")

    def tearDown(self):
        self.dir.cleanup()

    def install(self):
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            written = release.install(self.repo)
        return written, out.getvalue()

    def test_no_file_writes_a_minimal_one(self):
        (self.repo / "requirements.txt").write_text("requests==2.0\n")
        written, out = self.install()
        self.assertIn(".github/dependabot.yml", written)
        text = (self.repo / ".github/dependabot.yml").read_text()
        found = entries(text)
        self.assertEqual(sorted(found), ["github-actions", "pip"])
        self.assertEqual(found["pip"]["exclude-paths"], [".github/rab/**"])
        self.assertEqual(found["github-actions"]["directory"], "/")
        self.assertEqual(release.dependabot_problems(text), [])
        self.assertIn("wrote .github/dependabot.yml (github-actions, pip, weekly)", out)
        self.assertEqual(release.vendored(self.repo), [], "the configuration is the repository's, not the kit's")
        # Installing again changes nothing.
        written, out = self.install()
        self.assertNotIn(".github/dependabot.yml", written)
        self.assertEqual((self.repo / ".github/dependabot.yml").read_text(), text)

    def test_a_package_json_adds_an_npm_entry(self):
        (self.repo / "package.json").write_text('{"name": "x"}\n')
        self.install()
        found = entries((self.repo / ".github/dependabot.yml").read_text())
        self.assertEqual(sorted(found), ["github-actions", "npm"])
        self.assertEqual(found["npm"]["exclude-paths"], [".github/rab/**"])

    def test_the_copy_carries_deploy_site_s_npm_files(self):
        written, _ = self.install()
        for path in [".github/rab/deploy-site/package.json", ".github/rab/deploy-site/package-lock.json"]:
            self.assertIn(path, written)
        self.assertEqual(release.kit_layout(["deploy-site/package.json", "deploy-site/package-lock.json",
                                             "node_modules/x/package.json", "docs/package.json"])
                         , {".github/rab/deploy-site/package.json": "deploy-site/package.json",
                            ".github/rab/deploy-site/package-lock.json": "deploy-site/package-lock.json",
                            ".github/rab/docs/package.json": "docs/package.json"})

    def test_no_ecosystem_writes_nothing(self):
        self.assertEqual(release.install_dependabot(self.repo), (None, []))
        self.assertFalse((self.repo / ".github/dependabot.yml").exists())
        # After an install the starter release.yml pins actions: github-actions only.
        self.install()
        self.assertEqual(sorted(entries((self.repo / ".github/dependabot.yml").read_text())), ["github-actions"])

    def test_an_existing_file_is_edited_in_place(self):
        (self.repo / ".github").mkdir()
        (self.repo / ".github/dependabot.yml").write_text(EXISTING)
        written, out = self.install()
        self.assertIn(".github/dependabot.yml", written)
        self.assertEqual((self.repo / ".github/dependabot.yml").read_text(), release.exclude_vendored(EXISTING)[0])
        self.assertIn("updates[2] (pip): exclude-paths += .github/rab/**", out)
        written, out = self.install()
        self.assertNotIn(".github/dependabot.yml", written)
        self.assertNotIn("Dependabot", out)

    def test_the_yaml_spelling_is_used_when_that_is_the_file(self):
        (self.repo / ".github").mkdir()
        (self.repo / ".github/dependabot.yaml").write_text(EXISTING)
        written, _ = self.install()
        self.assertIn(".github/dependabot.yaml", written)
        self.assertFalse((self.repo / ".github/dependabot.yml").exists())

    def test_check_warns_when_dependabot_would_scan_the_copy(self):
        self.assertEqual(release.dependabot_warnings(self.repo), [], "no copy, no configuration")
        self.install()
        self.assertEqual(release.dependabot_warnings(self.repo), [])
        (self.repo / ".github/dependabot.yml").write_text(EXISTING)
        warnings = release.dependabot_warnings(self.repo)
        self.assertEqual(len(warnings), 3, warnings)
        self.assertIn(".github/dependabot.yml: updates[1] (github-actions) would scan the installed copy: add "
                      ".github/rab/**, .github/workflows/rab-build.yml to its exclude-paths (release.py install does)",
                      warnings)
        # Through the command: a warning, not a failure of `check` itself.
        files = {"rab.yml": 'packages:\n  - name: tool\n    registry: npm\n    manifest: package.json\n'
                            '    version: "1.0.0"\n',
                 "package.json": '{"name": "tool", "version": "1.0.0"}\n'}
        for name, text in files.items():
            (self.repo / name).write_text(text)
        # Outside Actions, so the warning has its terminal prefix (in CI it is ::warning::).
        with mock.patch.object(release, "root", return_value=self.repo), \
                mock.patch.dict("os.environ", {"GITHUB_ACTIONS": "false"}), \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err, \
                mock.patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(release.main(["check"]), 0)
        self.assertIn("warning: .github/dependabot.yml: updates[2] (pip) would scan the installed copy", err.getvalue())

    def test_unreadable_yaml_is_left_alone(self):
        (self.repo / ".github").mkdir()
        (self.repo / ".github/dependabot.yml").write_text("updates: [\n")
        written, out = self.install()
        self.assertNotIn(".github/dependabot.yml", written)
        self.assertIn("left .github/dependabot.yml alone: it is not YAML", out)
        self.assertIn("not YAML", release.dependabot_warnings(self.repo)[0])


class OwnDependabot(unittest.TestCase):
    """rab's own Dependabot covers every pin an install copies."""

    def setUp(self):
        import yaml
        self.config = yaml.safe_load((KIT / ".github/dependabot.yml").read_text())

    def directories(self, ecosystem):
        found = []
        for update in self.config["updates"]:
            if update["package-ecosystem"] == ecosystem:
                found += update.get("directories") or [update["directory"]]
        return found

    def test_every_action_and_workflow_is_listed(self):
        listed = self.directories("github-actions")
        for action in sorted(KIT.glob("*/action.yml")):
            self.assertIn(f"/{action.parent.name}", listed)
        for directory in ["/", "/workflows", "/templates"]:
            self.assertIn(directory, listed)

    def test_every_hashed_requirements_file_is_listed(self):
        listed = self.directories("pip")
        for lock in sorted(KIT.glob("*/requirements.txt")):
            self.assertIn(f"/{lock.parent.name}", listed)

    def test_requirements_in_and_txt_agree(self):
        # Dependabot bumps the pins; a bump must reach both files (the header
        # of requirements.txt says how to compile it again).
        for source in sorted(KIT.glob("*/requirements.in")):
            lock = (source.parent / "requirements.txt").read_text()
            for name, version in re.findall(r"^([\w.-]+)==(\S+)", source.read_text(), re.M):
                self.assertRegex(lock, rf"(?mi)^{re.escape(name)}=={re.escape(version)}[ ;]",
                                 f"{source.relative_to(KIT)}: {name}=={version} is not what requirements.txt pins")


class Latest(unittest.TestCase):
    """`status` compares the installed copy with rab's latest release."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.repo = Path(self.dir.name) / "repo"
        self.repo.mkdir()
        sh(self.repo, "git", "init", "-q", "-b", "main")
        with mock.patch("sys.stdout", new_callable=io.StringIO):
            release.install(self.repo)
        self.latest = json.loads((FIXTURES / "releases-latest.json").read_text())
        # The recorded tree of v2.3.0, with the kit's files as this copy has them
        # (files the kit gained since, like deploy-site's, are added).
        self.tree = json.loads((FIXTURES / "tree-v2.3.0.json").read_text())
        layout = {kit: installed for installed, kit in release.kit_files().items()}
        layout = {kit.relative_to(KIT).as_posix(): installed for kit, installed in layout.items()}
        listed = {e["path"] for e in self.tree["tree"]}
        self.tree["tree"] += [{"path": path, "mode": "100644", "type": "blob", "sha": "", "size": 0}
                              for path in layout if path not in listed]
        for entry in self.tree["tree"]:
            if entry["path"] in layout:
                entry["sha"] = release.git_blob_sha((self.repo / layout[entry["path"]]).read_bytes())
        self.set_version("v2.3.0")

    def tearDown(self):
        self.dir.cleanup()

    def set_version(self, version):
        path = self.repo / release.MANIFEST
        manifest = json.loads(path.read_text())
        manifest["version"] = version
        path.write_text(json.dumps(manifest))

    def fetch(self, path):
        self.asked.append(path)
        if path == "/repos/buchochelliq-labs/release-asset-bundle/releases/latest":
            return self.latest
        if path == "/repos/buchochelliq-labs/release-asset-bundle/git/trees/v2.3.0?recursive=1":
            return self.tree
        raise AssertionError(path)

    def lines(self, **kwargs):
        self.asked = []
        return release.latest_lines(self.repo, fetch=self.fetch, offline_mode=False, **kwargs)

    def entry(self, path):
        return next(e for e in self.tree["tree"] if e["path"] == path)

    def test_the_blob_id_is_git_s(self):
        blob = subprocess.run(["git", "hash-object", "--stdin"], input=b"hello\n", capture_output=True, check=True)
        self.assertEqual(release.git_blob_sha(b"hello\n"), blob.stdout.decode().strip())

    def test_up_to_date(self):
        self.assertEqual(self.lines(), ["rab v2.3.0 installed; v2.3.0 is the latest release, and the copy matches it"])
        self.assertEqual(len(self.asked), 2, "two requests, within the unauthenticated limit")

    def test_behind_lists_the_pinned_files_that_differ(self):
        self.set_version("v2.2.0")
        self.entry("publish-pypi/requirements.txt")["sha"] = "0" * 40
        self.entry("gate/action.yml")["sha"] = "1" * 40
        self.tree["tree"].append({"path": "publish-new/action.yml", "mode": "100644", "type": "blob",
                                  "sha": "2" * 40, "size": 1})
        self.tree["tree"] = [e for e in self.tree["tree"] if e["path"] != "publish-vscode/action.yml"]
        lines = self.lines()
        self.assertEqual(lines[0], "rab v2.2.0 installed; v2.3.0 is the latest release: install it again from a "
                                   "checkout of v2.3.0 (git -C ../release-asset-bundle checkout v2.3.0, then "
                                   "release.py install)")
        self.assertEqual(lines[1:], ["  files that differ from v2.3.0:",
                                     "    .github/rab/gate/action.yml",
                                     "    .github/rab/publish-new/action.yml (new in v2.3.0)",
                                     "    .github/rab/publish-pypi/requirements.txt",
                                     "    .github/rab/publish-vscode/action.yml (not in v2.3.0)"])

    def test_a_copy_from_a_commit_after_the_release_is_not_behind(self):
        self.set_version("v2.3.0-4-gabc1234")
        self.entry("scripts/release.py")["sha"] = "0" * 40
        self.assertEqual(self.lines(), ["rab v2.3.0-4-gabc1234 installed; v2.3.0 is the latest release",
                                        "  files that differ from v2.3.0:", "    .github/rab/scripts/release.py"])

    def test_versions(self):
        self.assertEqual(release.release_key("v2.3.0"), ((2, 3, 0), 0))
        self.assertEqual(release.release_key("v2.3.0-4-gabc1234-dirty"), ((2, 3, 0), 4))
        self.assertIsNone(release.release_key("78d63d8-dirty"))

    def test_offline_asks_nothing(self):
        self.asked = []
        self.assertEqual(release.latest_lines(self.repo, fetch=self.fetch, offline_mode=True),
                         ["rab v2.3.0 installed; not compared with the latest release (offline)"])
        self.assertEqual(self.asked, [])
        with mock.patch.dict("os.environ", {"RAB_OFFLINE": "1"}):
            self.assertIn("(offline)", release.latest_lines(self.repo, fetch=self.fetch)[0])

    def test_github_not_answering_is_not_a_failure(self):
        def unreachable(path):
            raise URLError("getaddrinfo failed")
        self.assertEqual(release.latest_lines(self.repo, fetch=unreachable, offline_mode=False),
                         ["rab v2.3.0 installed; GitHub did not say which release is the latest "
                          "(getaddrinfo failed): not compared"])

        def rate_limited(path):
            return {"message": "API rate limit exceeded"}
        self.assertIn("(KeyError): not compared",
                      release.latest_lines(self.repo, fetch=rate_limited, offline_mode=False)[0])

    def test_no_installed_copy(self):
        self.assertEqual(release.latest_lines(Path(self.dir.name), fetch=self.fetch, offline_mode=False),
                         [f"rab: no installed copy ({release.MANIFEST} is missing)"])

    def test_status_and_check_without_rab_yml_say_so(self):
        # The copy is installed, rab.yml not yet written: a message, not a traceback.
        for command in (["status", "--offline"], ["check"]):
            with mock.patch.object(release, "root", return_value=self.repo), \
                    mock.patch("sys.stdout", new_callable=io.StringIO) as out, \
                    mock.patch("sys.stderr", new_callable=io.StringIO) as err:
                self.assertEqual(release.main(command), 1, command)
            self.assertIn(f"error: no rab.yml in {self.repo}: write one (see Getting started", err.getvalue())
            if command[0] == "status":
                self.assertIn("not compared with the latest release (offline)", out.getvalue())

    def test_status_prints_it_first(self):
        files = {"rab.yml": 'packages:\n  - name: tool\n    registry: npm\n    manifest: package.json\n'
                            '    version: "1.0.0"\n',
                 "package.json": '{"name": "tool", "version": "1.0.0"}\n'}
        for name, text in files.items():
            (self.repo / name).write_text(text)
        with mock.patch.object(release, "root", return_value=self.repo), \
                mock.patch.object(release, "status_lines", return_value=["Release 1.0.0"]), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(release.main(["status", "--offline"]), 0)
        self.assertEqual(out.getvalue(), "rab v2.3.0 installed; not compared with the latest release (offline)\n"
                                         "Release 1.0.0\n")


if __name__ == "__main__":
    unittest.main()
