"""rab releases itself with rab (docs/releasing-rab.md): the `rab` package in
rab.yml, its manifest, notes and tarball, the release workflow, and the
installed copy of the previous release that runs it."""

import fnmatch
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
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


class StartRelease(unittest.TestCase):
    """start-release.yml: `release.py tag` from the Actions tab."""

    def setUp(self):
        self.text = (KIT / ".github/workflows/start-release.yml").read_text(encoding="utf-8")
        self.workflow = yaml.safe_load(self.text)
        self.plan, self.release = self.workflow["jobs"]["plan"], self.workflow["jobs"]["release"]

    def test_only_the_button_on_main_starts_it_and_it_plans_by_default(self):
        self.assertEqual(list(self.workflow[True]), ["workflow_dispatch"])
        self.assertIs(self.workflow[True]["workflow_dispatch"]["inputs"]["dry_run"]["default"], True)
        self.assertEqual(self.plan["if"], "github.ref == 'refs/heads/main'")

    def test_the_plan_has_no_credential_and_tags_nothing(self):
        self.assertEqual(self.plan["permissions"], {"contents": "read", "actions": "read"})
        self.assertNotIn("environment", self.plan)
        self.assertNotIn("secrets.", str(self.plan))
        self.assertIn("args=(tag --dry-run)", self.plan["steps"][-1]["run"])

    def test_a_release_needs_the_plan_and_the_environment(self):
        self.assertEqual(self.release["needs"], "plan")
        self.assertIn("!inputs.dry_run && needs.plan.outputs.due == 'true'", self.release["if"])
        self.assertEqual(self.release["environment"], "release")
        minted = self.release["steps"][0]["with"]
        self.assertEqual({k: v for k, v in minted.items() if k.startswith("permission-")},
                         {"permission-contents": "write"})

    def test_a_plan_that_changed_since_its_approval_tags_nothing(self):
        # The step itself, against a stand-in for the installed release.py.
        plan = self.plan["steps"][-1]["run"]
        names = [step.get("name") for step in self.release["steps"]]
        check = names.index("Check the plan is still the approved one")
        self.assertEqual(names[check + 1:], ["Tag the release and wait for it"])
        self.assertEqual(self.release["steps"][check]["env"]["APPROVED"], "${{ needs.plan.outputs.plan }}")
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            script = folder / ".github/rab/scripts/release.py"
            script.parent.mkdir(parents=True)

            def run(step, sha, **env):
                script.write_text(f"print('Release 1.2.3 from {sha}')\nprint('Dry run: nothing was tagged.')\n",
                                  encoding="utf-8")
                return subprocess.run(["bash", "-eo", "pipefail", "-c", step], cwd=folder, capture_output=True, text=True,
                                      env={**os.environ, "RUNNER_TEMP": str(folder), "RELEASE": "1.2.3",
                                           "GITHUB_OUTPUT": str(folder / "output"),
                                           "GITHUB_STEP_SUMMARY": str(folder / "summary"), **env})

            self.assertEqual(run(plan, "a" * 40).returncode, 0)
            output = dict(line.split("=", 1) for line in (folder / "output").read_text().splitlines())
            self.assertEqual(output["due"], "true")
            step = self.release["steps"][check]["run"]
            self.assertEqual(run(step, "a" * 40, APPROVED=output["plan"]).returncode, 0)
            moved = run(step, "b" * 40, APPROVED=output["plan"])
            self.assertEqual(moved.returncode, 1)
            self.assertIn("nothing was tagged", moved.stdout)

    def test_it_runs_the_installed_copy_never_the_version_being_released(self):
        runs = [step["run"] for job in (self.plan, self.release) for step in job["steps"] if "release.py" in step.get("run", "")]
        self.assertEqual(len(runs), 3)
        for run in runs:
            self.assertEqual(run.count("release.py"), run.count(".github/rab/scripts/release.py"))

    def test_the_installed_copy_still_ends_a_plan_with_the_line_it_looks_for(self):
        # And so does the version being released, which is installed next.
        for script in (".github/rab/scripts/release.py", "scripts/release.py"):
            self.assertIn('print("Dry run: nothing was tagged.")', (KIT / script).read_text(encoding="utf-8"))
        self.assertIn("grep -qx 'Dry run: nothing was tagged.'", self.plan["steps"][-1]["run"])

    def test_it_does_not_wait_in_the_release_runs_own_queue(self):
        # release.yml holds the group `release`: waiting for it from inside
        # that group would keep it from ever starting.
        run = yaml.safe_load((KIT / ".github/workflows/release.yml").read_text(encoding="utf-8"))
        self.assertNotEqual(self.workflow["concurrency"]["group"], run["concurrency"]["group"])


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


class LoneArtifact(unittest.TestCase):
    """download-artifact extracts a lone matching artifact straight into
    dist/, not dist/<name>/; every `release--*` download in rab's release.yml
    and the template is followed by the step that gives it a directory the
    publish actions find (v2.4.5's first run failed in publish-github
    without it). It needs no permission beyond the job's own."""

    STEP = "A lone artifact keeps its own directory"

    def check(self, path):
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        seen = 0
        for name, job in workflow["jobs"].items():
            steps = job.get("steps", [])
            for i, step in enumerate(steps):
                if not str(step.get("uses", "")).startswith("actions/download-artifact@"):
                    continue
                if step.get("with", {}).get("pattern") != "release--*":
                    continue
                seen += 1
                after = steps[i + 1] if i + 1 < len(steps) else {}
                self.assertEqual(after.get("name"), self.STEP, f"{path.name}: {name}")
                self.assertEqual(after.get("if"), step.get("if", "always()"), f"{path.name}: {name}")
                self.assertIn("gate", job.get("needs", []), f"{path.name}: {name} reads the gate's selection")
                # `record` runs after failures too; an unowned lone artifact
                # must not stop it writing the record.
                self.assertEqual(after.get("continue-on-error", False), name == "record", f"{path.name}: {name}")
        self.assertGreater(seen, 0, path.name)

    def test_rab_s_release_workflow(self):
        self.check(KIT / ".github/workflows/release.yml")

    def test_the_template(self):
        self.check(KIT / "templates/release.yml")

    def test_a_lone_artifact_moves_into_its_package_s_directory(self):
        import tempfile
        workflow = yaml.safe_load((KIT / "templates/release.yml").read_text(encoding="utf-8"))
        script = next(s["run"] for job in workflow["jobs"].values() for s in job.get("steps", [])
                      if s.get("name") == self.STEP)
        rab = {"name": "rab", "registry": "github", "slug": "rab"}
        crate = {"name": "c", "registry": "crates.io", "slug": "c"}
        wheel = {"name": "w", "registry": "pypi", "slug": "w"}
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)

            def run(files, selection):
                subprocess.run(["rm", "-rf", str(work / "dist")], check=True)
                (work / "dist").mkdir()
                for f in files:
                    (work / "dist" / f).parent.mkdir(parents=True, exist_ok=True)
                    (work / "dist" / f).write_text("x")
                r = subprocess.run(["bash", "-e", "-c", script], cwd=work, capture_output=True, text=True,
                                   env={"PATH": "/usr/bin:/bin", "SELECTION": json.dumps(selection)})
                return r.returncode, sorted(str(p.relative_to(work)) for p in (work / "dist").rglob("*")
                                            if p.is_file())

            # A lone artifact goes to the one package that builds; crates do not.
            self.assertEqual(run(["rab-1.tar.gz", "rab-1.tar.gz.sha256"], [crate, rab]),
                             (0, ["dist/release--rab--lone/rab-1.tar.gz",
                                  "dist/release--rab--lone/rab-1.tar.gz.sha256"]))
            # Several artifacts already have their directories.
            self.assertEqual(run(["release--rab--a/f", "release--w--b/g"], [rab, wheel]),
                             (0, ["dist/release--rab--a/f", "dist/release--w--b/g"]))
            # Loose files that no single package can own fail.
            self.assertEqual(run(["f"], [rab, wheel])[0], 1)
            self.assertEqual(run([], [rab]), (0, []))
