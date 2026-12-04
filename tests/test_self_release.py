"""rab releases itself with rab (docs/releasing-rab.md): the `rab` package in
rab.yml, its manifest, notes and tarball, the release workflow, and the
installed copy of the previous release that runs it."""

import fnmatch
import json
from pathlib import Path
import re
import subprocess
import sys
import tomllib
import unittest

import yaml

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT / "scripts"))
import changelog_section  # noqa: E402
import release  # noqa: E402


def rab_package():
    config = release.load(release.files_on_disk(KIT))
    return config, next(p for p in config.packages if p.name == "rab")


class Version(unittest.TestCase):
    def test_the_manifest_is_the_script_s_version(self):
        # `release.py sync` copies pyproject.toml's version into rab.yml; this
        # keeps pyproject.toml at VERSION, so the three never drift.
        project = tomllib.loads((KIT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        self.assertEqual(project["name"], "rab")
        self.assertEqual(project["version"], release.VERSION,
                         "bump pyproject.toml with VERSION, then run release.py sync")
        self.assertEqual(rab_package()[1].version, release.VERSION)

    def test_rab_yml_passes_the_check(self):
        self.assertEqual(release.check(release.files_on_disk(KIT)), [])


class Tags(unittest.TestCase):
    def test_the_github_release_stays_on_vX_Y_Z(self):
        # Every rab release is a GitHub release on vX.Y.Z (release.py status
        # reads the latest), and the GitHub release goes on the record tag.
        config, package = rab_package()
        self.assertEqual(package.registry, "github")
        self.assertEqual(package.tag, f"v{release.VERSION}")
        self.assertEqual(config.name_from, "rab")
        self.assertEqual(config.tag, f"release-{release.VERSION}")

    def test_the_workflow_starts_from_the_release_tag(self):
        workflow = yaml.safe_load((KIT / ".github/workflows/release.yml").read_text(encoding="utf-8"))
        trigger = workflow[True]  # YAML 1.1 reads `on` as true
        self.assertEqual(trigger["push"]["tags"], ["release-*"])
        config = rab_package()[0]
        self.assertTrue(fnmatch.fnmatch(config.tag, "release-*"))
        self.assertFalse(fnmatch.fnmatch(rab_package()[1].tag, "release-*"))
        jobs = workflow["jobs"]
        self.assertEqual(jobs["ci"]["uses"], "./.github/workflows/ci.yml")
        self.assertIn("ref", jobs["ci"]["with"])
        self.assertEqual(set(jobs["record"]["needs"]), set(jobs) - {"record"})
        for name, job in jobs.items():
            for step in job.get("steps", []):
                uses = step.get("uses", "")
                self.assertFalse(uses.startswith("./") and not uses.startswith("./.github/rab/"),
                                 f"{name}: {uses} must be the installed copy, not the working tree")

    def test_ci_can_be_called_on_a_commit(self):
        ci = yaml.safe_load((KIT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
        self.assertEqual(ci[True]["workflow_call"]["inputs"]["ref"]["type"], "string")
        self.assertIn("pull_request", ci[True])
        self.assertIn("push", ci[True])


class InstalledCopy(unittest.TestCase):
    def test_it_is_a_released_version_no_newer_than_this_one(self):
        manifest = json.loads((KIT / ".github/rab/manifest.json").read_text(encoding="utf-8"))
        match = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", manifest["version"])
        self.assertIsNotNone(match, f"install from a release tag, not {manifest['version']}")
        installed = tuple(map(int, match.groups()))
        self.assertLessEqual(installed, tuple(map(int, release.VERSION.split("."))))

    def test_it_is_unmodified(self):
        self.assertEqual(release.vendored(KIT), [])


class Shipped(unittest.TestCase):
    def tracked(self):
        try:
            out = subprocess.run(["git", "ls-files", "-z"], cwd=KIT, capture_output=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("not a git checkout")
        return [p for p in out.decode().split("\0") if p]

    def test_paths_cover_every_file_the_tarball_ships(self):
        # The tarball is `git archive` of the commit, with .github/ export-ignored:
        # every other tracked file is shipped, so the split check must see it.
        package = rab_package()[1]
        self.assertIn("/.github export-ignore", (KIT / ".gitattributes").read_text(encoding="utf-8"))
        shipped = [p for p in self.tracked() if not p.startswith(".github/")]
        loose = [p for p in shipped if not any(fnmatch.fnmatch(p, pattern) for pattern in package.shipped)]
        self.assertEqual(loose, [], "add these to the rab package's `paths` in rab.yml")


class Notes(unittest.TestCase):
    TEXT = ("# Versions\n\n## Changelog\n\n### Unreleased\n\nNext.\n\n### v1.2.0\n\n**Added: x.**\n\n"
            "#### Detail\n\nMore.\n\n### v1.1.0\n\nOlder.\n\n### v1.0.0\n\n")

    def test_a_version_s_section(self):
        self.assertEqual(changelog_section.section(self.TEXT, "1.2.0"), "**Added: x.**\n\n#### Detail\n\nMore.")
        self.assertEqual(changelog_section.section(self.TEXT, "1.1.0"), "Older.")
        self.assertEqual(changelog_section.section(self.TEXT, "1.0.0"), "")
        self.assertIsNone(changelog_section.section(self.TEXT, "1.3.0"))
        self.assertIsNone(changelog_section.section(self.TEXT, "1.2"))

    def test_the_command_fails_without_a_section(self):
        script = KIT / "scripts" / "changelog_section.py"
        ok = subprocess.run([sys.executable, str(script), release.VERSION], capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertTrue(ok.stdout.strip())
        missing = subprocess.run([sys.executable, str(script), "0.0.0"], capture_output=True, text=True)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("no `### v0.0.0` section", missing.stderr)

    def test_rab_yml_runs_it(self):
        self.assertEqual(dict(rab_package()[1].github)["notes"], 'python3 scripts/changelog_section.py "$VERSION"')


if __name__ == "__main__":
    unittest.main()
