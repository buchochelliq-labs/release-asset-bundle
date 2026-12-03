"""release.py sites: the `sites:` descriptor, its check, rendering each host's
files, deploying (wrangler faked through RAB_WRANGLER) and verifying (HTTP
faked). Nothing here reaches the network or Cloudflare."""

import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import release  # noqa: E402

KIT = Path(__file__).resolve().parent.parent

MARKETPLACE = """
sites:
  - name: marketplace
    root: _site
    build: python3 scripts/build_site.py --out _site
    cache:
      - { path: /index.json, max_age: 60 }
      - { path: /index.json.minisig, max_age: 60 }
      - { path: /keys/*, max_age: 300 }
      - { path: /packages/*.json, max_age: 31536000, immutable: true }
    headers:
      - { path: /*, set: { X-Content-Type-Options: nosniff } }
    verify: [index.json, index.json.minisig]
    targets:
      - kind: cloudflare
        project: rs-rich-marketplace
        domain: marketplace.buchochelliq-labs.com
      - kind: github-pages
"""


def reader(text, extra=None):
    files = {"rab.yml": text, **(extra or {})}

    def read(path):
        if path not in files:
            raise FileNotFoundError(path)
        return files[path]
    return read


def site_yaml(**fields):
    """One site's rab.yml with `fields` merged over a minimal valid site."""
    import yaml
    site = {"name": "docs", "root": "site", "targets": [{"kind": "github-pages"}], **fields}
    return yaml.safe_dump({"sites": [site]}, sort_keys=False)


def errors_of(**fields):
    return release.check(reader(site_yaml(**fields)))


class Descriptor(unittest.TestCase):
    def test_the_marketplace_passes_without_packages(self):
        self.assertEqual(release.check(reader(MARKETPLACE)), [])
        [site] = release.load_sites(reader(MARKETPLACE))
        self.assertEqual(site.name, "marketplace")
        self.assertEqual([release.target_name(t) for t in site.targets], ["cloudflare", "github-pages"])

    def test_a_sites_only_file_has_nothing_to_release(self):
        with self.assertRaisesRegex(ValueError, "no packages, only sites: there is nothing to release"):
            release.load(reader(MARKETPLACE))

    def test_sites_beside_packages_are_checked_too(self):
        text = textwrap.dedent("""
            packages:
              - name: tool
                registry: crates.io
                manifest: Cargo.toml
                version: "0.1.0"
            sites:
              - name: docs
                root: site
                targets: [{kind: netlify}]
            """)
        errors = release.check(reader(text, {"Cargo.toml": '[package]\nname = "tool"\nversion = "0.1.0"\n'}))
        self.assertEqual(errors, ["site docs: unknown target kind 'netlify' (use cloudflare, github-pages)"])

    def test_names_kinds_and_target_fields(self):
        import yaml
        text = yaml.safe_dump({"sites": [
            {"name": "docs", "root": "site", "targets": [{"kind": "github-pages"}]},
            {"name": "docs", "root": "site", "targets": [{"kind": "github-pages"}]},
            {"name": "Bad Name", "root": "site", "targets": [{"kind": "cloudflare"}]},
            {"name": "two", "root": "site", "targets": [
                {"kind": "cloudflare", "project": "x", "zone": "y"},
                {"kind": "cloudflare", "project": "Not_Valid", "domain": "https://x.example.com"}]},
        ]})
        self.assertEqual(release.check(reader(text)), [
            "site docs: listed twice",
            "site Bad Name: name is lowercase letters, digits, - and _ (e.g. docs)",
            "site Bad Name target cloudflare: cloudflare needs project",
            "site two target cloudflare: cloudflare does not take zone",
            "site two: two targets are named cloudflare; give one a `name:`",
            "site two target cloudflare: project is a Worker name: lowercase letters, digits and dashes, "
            "at most 63 characters",
            "site two target cloudflare: domain is a host name, e.g. docs.example.com (no scheme, path or port)",
        ])

    def test_verify_timeout_per_target(self):
        self.assertEqual(errors_of(targets=[{"kind": "github-pages", "verify_timeout": 600},
                                            {"kind": "cloudflare", "project": "docs", "verify_timeout": 0}]), [])
        for bad in (-1, 1801, 1.5, "300", True, None):
            message = ("site docs target github-pages: verify_timeout is how long `verify` waits for the host to "
                       "serve the deploy, in whole seconds, 0 to 1800 (github-pages's default: 900)")
            self.assertEqual(errors_of(targets=[{"kind": "github-pages", "verify_timeout": bad}]), [message], bad)
        self.assertIn("(cloudflare's default: 60)",
                      errors_of(targets=[{"kind": "cloudflare", "project": "d", "verify_timeout": 9999}])[0])

    def test_two_targets_of_one_kind_are_told_apart_by_name(self):
        targets = [{"kind": "cloudflare", "name": "staging", "project": "docs-staging"},
                   {"kind": "cloudflare", "name": "production", "project": "docs"}]
        self.assertEqual(errors_of(targets=targets), [])
        [site] = release.load_sites(reader(site_yaml(targets=targets)))
        self.assertEqual(site.target("production")["project"], "docs")
        with self.assertRaisesRegex(ValueError, r"site docs has no target 'cloudflare' \(its targets: staging, "
                                                r"production\)"):
            site.target("cloudflare")

    def test_root_build_verify_and_unknown_fields(self):
        self.assertEqual(errors_of(root="../out"), ["site docs: root ../out must be inside the repository "
                                                    "(a relative path, no ..)"])
        self.assertEqual(errors_of(root="."), ["site docs: root is the built directory, not the repository itself"])
        self.assertEqual(errors_of(build=""), ["site docs: build is a bash command that writes the site into its root"])
        self.assertEqual(errors_of(verify=["/index.html", "a/../b", "*.json"]), [
            f"site docs: verify {f!r} is a file's path inside the built directory (e.g. index.json)"
            for f in ["/index.html", "a/../b", "*.json"]])
        self.assertEqual(errors_of(domain="x.example.com"), ["site docs: does not take domain"])
        self.assertEqual(errors_of(targets=[]), ["site docs: targets is a list of hosts, e.g. [{kind: github-pages}]"])

    def test_cache_values_and_paths(self):
        self.assertEqual(errors_of(cache=[{"path": "index.json", "max_age": 60}]), [
            "site docs: path 'index.json' is a pattern from the site's root, e.g. /index.json or /packages/*.json "
            "(letters, digits, ./_-~ and at most one *)"])
        self.assertEqual(errors_of(cache=[{"path": "/a/*/b/*", "max_age": 60}]),
                         ["site docs: path /a/*/b/* has more than one *; a host matches one"])
        self.assertEqual(errors_of(cache=[{"path": "/:name", "max_age": 60}])[0][:31], "site docs: path '/:name' is a p")
        for age in (True, -1, "60", 31536001, None):
            self.assertEqual(errors_of(cache=[{"path": "/x", "max_age": age}]), [
                "site docs: cache for /x: max_age is whole seconds, 0 to 31536000 (a year)"], age)
        self.assertEqual(errors_of(cache=[{"path": "/x", "max_age": 1, "immutable": "yes"}]),
                         ["site docs: cache for /x: immutable is true or false"])
        self.assertEqual(errors_of(cache=[{"path": "/x", "max_age": 0, "immutable": True}]),
                         ["site docs: cache for /x: immutable needs a max_age"])
        self.assertEqual(errors_of(cache=[{"path": "/x", "max_age": 1, "s_maxage": 2}]),
                         ["site docs: a cache rule does not take s_maxage"])

    def test_overlapping_rules_that_set_one_header_are_refused(self):
        self.assertEqual(errors_of(cache=[{"path": "/*", "max_age": 60}, {"path": "/packages/*.json", "max_age": 9}]),
                         ["site docs: /* and /packages/*.json can match the same path and both set cache; make the "
                          "patterns disjoint (hosts add the two together)"])
        headers = [{"path": "/*", "set": {"X-Frame-Options": "DENY"}},
                   {"path": "/embed/*", "set": {"x-frame-options": "SAMEORIGIN"}}]
        self.assertEqual(errors_of(headers=headers), [
            "site docs: /* and /embed/* can match the same path and both set x-frame-options; make the patterns "
            "disjoint (hosts add the two together)"])
        # Different headers on overlapping paths are fine: that is the marketplace.
        self.assertEqual(release.check(reader(MARKETPLACE)), [])

    def test_header_rules(self):
        self.assertEqual(errors_of(headers=[{"path": "/*", "set": {"Cache-Control": "no-store"}}]),
                         ["site docs: set Cache-Control with `cache:`, not `headers:`"])
        self.assertEqual(errors_of(headers=[{"path": "/*", "set": {"Bad Header": "x"}}]),
                         ["site docs: 'Bad Header' is not a header name"])
        self.assertEqual(errors_of(headers=[{"path": "/*", "set": {"X-A": "one\ntwo"}}]),
                         ["site docs: X-A's value is one line of text (quote it)"])
        self.assertEqual(errors_of(headers=[{"path": "/*", "set": {}}]),
                         ["site docs: headers for /*: set is a mapping of header to value"])

    def test_no_secrets_in_the_file(self):
        target = {"kind": "cloudflare", "project": "docs", "api_token": "abc"}
        self.assertEqual(errors_of(targets=[target]), [
            "sites.[0].targets.[0]: api_token looks like a credential; credentials come from the environment (for "
            "Cloudflare, CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID), never from rab.yml"
            .replace("sites.[0].targets.[0]", "sites[0].targets[0]")])
        self.assertIn("account_id looks like a credential",
                      errors_of(targets=[{"kind": "cloudflare", "project": "d", "account_id": "1"}])[0])
        self.assertIn("Authorization looks like a credential",
                      errors_of(headers=[{"path": "/*", "set": {"Authorization": "Bearer x"}}])[0])

    def test_patterns_overlap(self):
        cases = [("/index.json", "/index.json", True), ("/index.json", "/index.json.minisig", False),
                 ("/*", "/keys/a", True), ("/keys/*", "/packages/*.json", False), ("/*.json", "/packages/*", True),
                 ("/a/*", "/b/*", False), ("/*.json", "/*.js", False), ("/x*", "/xy*z", True)]
        for first, second, expected in cases:
            self.assertEqual(release.patterns_overlap(first, second), expected, (first, second))
            self.assertEqual(release.patterns_overlap(second, first), expected, (second, first))


class Render(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.built = Path(self.dir.name)
        (self.built / "index.json").write_text("{}\n")
        (self.built / "index.json.minisig").write_text("sig\n")  # a complete build: both verify files
        [self.site] = release.load_sites(reader(MARKETPLACE))

    def tearDown(self):
        self.dir.cleanup()

    def test_cloudflare_gets_a_headers_file(self):
        self.assertEqual(release.render_site(self.site, self.site.target("cloudflare"), self.built), ["_headers"])
        self.assertEqual((self.built / "_headers").read_text(), textwrap.dedent("""\
            # Written by rab (release.py site render) from rab.yml; do not edit.

            /index.json
              Cache-Control: public, max-age=60

            /index.json.minisig
              Cache-Control: public, max-age=60

            /keys/*
              Cache-Control: public, max-age=300

            /packages/*.json
              Cache-Control: public, max-age=31536000, immutable

            /*
              X-Content-Type-Options: nosniff
            """))

    def test_max_age_zero_revalidates_and_no_rules_write_nothing(self):
        site = release.Site("d", "site", cache=({"path": "/", "max_age": 0},),
                            targets=({"kind": "cloudflare", "project": "d"},))
        self.assertIn("/\n  Cache-Control: public, max-age=0, must-revalidate\n", release.headers_file(site))
        bare = release.Site("d", "site", targets=({"kind": "cloudflare", "project": "d"},))
        self.assertEqual(release.render_site(bare, bare.targets[0], self.built), [])
        self.assertFalse((self.built / "_headers").exists())

    def test_the_sites_own_headers_file_is_not_overwritten(self):
        (self.built / "_headers").write_text("/*\n  X-Mine: 1\n")
        with self.assertRaisesRegex(RuntimeError, "_headers is the site's own, not rab's"):
            release.render_site(self.site, self.site.target("cloudflare"), self.built)
        self.assertEqual((self.built / "_headers").read_text(), "/*\n  X-Mine: 1\n")
        # Pages takes no _headers, so the site's own file is left alone.
        self.assertEqual(release.render_site(self.site, self.site.target("github-pages"), self.built), [])
        self.assertTrue((self.built / "_headers").exists())

    def test_a_build_missing_a_verify_file_is_refused_before_upload(self):
        # The action's Pages steps upload right after `render`: an incomplete
        # build must fail there, not after deploy-pages replaced the live site.
        (self.built / "index.json.minisig").unlink()
        for kind in ("github-pages", "cloudflare"):
            with self.assertRaisesRegex(RuntimeError, "verify names index.json.minisig, which .* does not have"):
                release.render_site(self.site, self.site.target(kind), self.built)
            self.assertFalse((self.built / "_headers").exists(), "nothing written")
        (self.built / "index.json.minisig").write_text("sig\n")
        self.assertEqual(release.render_site(self.site, self.site.target("github-pages"), self.built), [])

    def test_pages_removes_rabs_file_for_cloudflare(self):
        release.render_site(self.site, self.site.target("cloudflare"), self.built)
        self.assertEqual(release.render_site(self.site, self.site.target("github-pages"), self.built), [])
        self.assertFalse((self.built / "_headers").exists(), "Pages would serve it as a page")

    def test_the_plan_shows_the_files_and_what_pages_ignores(self):
        plan = release.site_plan(reader(MARKETPLACE), self.built)
        [cloudflare, pages] = plan["sites"][0]["targets"]
        self.assertIn("/packages/*.json\n  Cache-Control: public, max-age=31536000, immutable",
                      cloudflare["files"]["_headers"])
        self.assertEqual(cloudflare["url"], "https://marketplace.buchochelliq-labs.com/")
        self.assertEqual(cloudflare["wrangler"]["routes"],
                         [{"pattern": "marketplace.buchochelliq-labs.com", "custom_domain": True}])
        self.assertEqual(cloudflare["command"][:3], ["npx", "--yes", f"wrangler@{release.WRANGLER_VERSION}"])
        self.assertEqual(pages["files"], {})
        self.assertEqual(pages["ignored"], ["cache", "headers"])
        only = release.site_plan(reader(MARKETPLACE), self.built, "marketplace", "github-pages")
        self.assertEqual([t["kind"] for t in only["sites"][0]["targets"]], ["github-pages"])

    def test_the_pages_url(self):
        pages = release.SITE_HOSTS["github-pages"]
        with mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "Org/rab-docs"}):
            self.assertEqual(pages.url(self.site, {"kind": "github-pages"}), "https://org.github.io/rab-docs/")
        with mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "org/org.github.io"}):
            self.assertEqual(pages.url(self.site, {"kind": "github-pages"}), "https://org.github.io/")
        self.assertEqual(pages.url(self.site, {"kind": "github-pages", "url": "https://docs.example.com"}),
                         "https://docs.example.com/")


FAKE_WRANGLER = """\
import json, os, sys
record = {"argv": sys.argv[1:], "token": os.environ.get("CLOUDFLARE_API_TOKEN") == "t0ken",
          "account": os.environ.get("CLOUDFLARE_ACCOUNT_ID")}
config = sys.argv[sys.argv.index("--config") + 1]
record["config"] = json.load(open(config))
record["headers"] = open(os.path.join(record["config"]["assets"]["directory"], "_headers")).read() \\
    if os.path.exists(os.path.join(record["config"]["assets"]["directory"], "_headers")) else None
json.dump(record, open(os.environ["FAKE_WRANGLER_LOG"], "w"))
print("Uploaded rs-rich-marketplace (1.20 sec)")
print("Deployed rs-rich-marketplace triggers (0.40 sec)")
print("  https://rs-rich-marketplace.example-sub.workers.dev")
sys.exit(int(os.environ.get("FAKE_WRANGLER_EXIT", "0")))
"""


class Deploy(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        base = Path(self.dir.name)
        self.built = base / "_site"
        self.built.mkdir()
        (self.built / "index.json").write_text('{"plugins": []}\n')
        (self.built / "index.json.minisig").write_text("sig\n")
        (base / "wrangler.py").write_text(FAKE_WRANGLER)
        self.log = base / "log.json"
        self.env = {"RAB_WRANGLER": f"{sys.executable} {base / 'wrangler.py'}", "FAKE_WRANGLER_LOG": str(self.log),
                    "CLOUDFLARE_API_TOKEN": "t0ken", "CLOUDFLARE_ACCOUNT_ID": "acc123"}
        [self.site] = release.load_sites(reader(MARKETPLACE))

    def tearDown(self):
        self.dir.cleanup()

    def deploy(self, target, env=None, **kwargs):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {**self.env, **(env or {})}), contextlib.redirect_stdout(out):
            url = release.deploy_site(self.site, target, Path(self.dir.name), self.built, verify=False, **kwargs)
        return url, out.getvalue()

    def test_wrangler_deploys_an_assets_only_worker_on_the_custom_domain(self):
        url, printed = self.deploy(self.site.target("cloudflare"))
        self.assertEqual(url, "https://marketplace.buchochelliq-labs.com/")
        record = json.loads(self.log.read_text())
        self.assertEqual(record["argv"][:2], ["deploy", "--config"])
        self.assertTrue(record["token"], "the token reaches wrangler through the environment")
        self.assertEqual(record["account"], "acc123")
        self.assertEqual(record["config"], {
            "name": "rs-rich-marketplace", "compatibility_date": release.COMPATIBILITY_DATE,
            "assets": {"directory": str(self.built.resolve()), "html_handling": "auto-trailing-slash",
                       "not_found_handling": "404-page"},
            "workers_dev": False, "preview_urls": False,
            "routes": [{"pattern": "marketplace.buchochelliq-labs.com", "custom_domain": True}]})
        self.assertIn("/keys/*\n  Cache-Control: public, max-age=300", record["headers"], "rendered before deploy")
        self.assertNotIn("t0ken", printed)
        self.assertNotIn("acc123", printed)
        self.assertNotIn("api_token", json.dumps(record["config"]).lower())

    def test_without_a_domain_the_workers_dev_url_is_used(self):
        target = {"kind": "cloudflare", "project": "rs-rich-marketplace"}
        url, _ = self.deploy(target)
        self.assertEqual(url, "https://rs-rich-marketplace.example-sub.workers.dev/")
        record = json.loads(self.log.read_text())
        self.assertTrue(record["config"]["workers_dev"])
        self.assertNotIn("routes", record["config"])

    def test_the_default_command_is_the_pinned_wrangler(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("RAB_WRANGLER", None)
            self.assertEqual(release.SITE_HOSTS["cloudflare"].command("/t/w.json"),
                             ["npx", "--yes", f"wrangler@{release.WRANGLER_VERSION}", "deploy", "--config",
                              "/t/w.json"])
        self.assertRegex(release.WRANGLER_VERSION, r"^\d+\.\d+\.\d+$", "an exact version")

    def test_missing_credentials_are_named_not_printed(self):
        with self.assertRaisesRegex(RuntimeError, "set CLOUDFLARE_API_TOKEN in the environment"):
            self.deploy(self.site.target("cloudflare"), env={"CLOUDFLARE_API_TOKEN": ""})
        self.assertFalse(self.log.exists(), "wrangler did not run")

    def test_a_failed_wrangler_fails_the_deploy(self):
        with self.assertRaisesRegex(RuntimeError, r"wrangler deploy failed \(exit 3\)"):
            self.deploy(self.site.target("cloudflare"), env={"FAKE_WRANGLER_EXIT": "3"})

    def test_a_verify_file_the_build_lacks_fails_before_deploying(self):
        (self.built / "index.json.minisig").unlink()
        with self.assertRaisesRegex(RuntimeError, "verify names index.json.minisig"):
            self.deploy(self.site.target("cloudflare"))
        self.assertFalse(self.log.exists())

    def test_pages_deploys_from_the_action(self):
        with self.assertRaisesRegex(RuntimeError, "GitHub Pages deploys from a workflow"):
            self.deploy(self.site.target("github-pages"))

    def test_the_build_runs_with_site_and_out(self):
        site = release.Site("docs", "out", build='mkdir -p "$OUT" && echo "$SITE" > "$OUT/index.html"',
                            targets=({"kind": "github-pages"},))
        with contextlib.redirect_stdout(io.StringIO()):
            directory = release.build_site(site, Path(self.dir.name))
        self.assertEqual((directory / "index.html").read_text(), "docs\n")
        with self.assertRaisesRegex(RuntimeError, "missing is not a directory"):
            release.build_site(release.Site("x", "missing"), Path(self.dir.name))


class Verify(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.built = Path(self.dir.name)
        (self.built / "index.json").write_bytes(b'{"plugins": []}\n')
        (self.built / "index.json.minisig").write_bytes(b"sig\n")
        [self.site] = release.load_sites(reader(MARKETPLACE))
        self.slept = []

    def tearDown(self):
        self.dir.cleanup()

    def verify(self, fetch, waits=(6, 6), progress=None):
        return release.verify_site(self.site, self.built, "https://m.example.com", fetch=fetch, waits=waits,
                                   sleep=self.slept.append, progress=progress)

    def serving(self, files, log=None):
        def fetch(url):
            if log is not None:
                log.append(url)
            path = url.split("https://m.example.com/")[1].split("?")[0]
            return (200, files[path]) if path in files else (404, b"")
        return fetch

    def test_matching_files_pass_with_a_cache_busting_query(self):
        urls = []
        lines = self.verify(self.serving({"index.json": b'{"plugins": []}\n', "index.json.minisig": b"sig\n"}, urls))
        digest = hashlib.sha256(b'{"plugins": []}\n').hexdigest()
        self.assertIn(f"https://m.example.com/index.json: sha256 {digest} matches the build", lines)
        self.assertTrue(all("?rab-verify=" in url for url in urls))
        self.assertEqual(self.slept, [])

    def test_a_host_that_catches_up_passes_after_a_retry(self):
        calls = []

        def fetch(url):
            calls.append(url)
            body = b"old\n" if len(calls) <= 2 else (b'{"plugins": []}\n' if "index.json?" in url else b"sig\n")
            return 200, body
        self.assertEqual(len(self.verify(fetch)), 2)
        self.assertEqual(len(self.slept), 1)

    def test_a_mismatch_fails_loudly(self):
        fetch = self.serving({"index.json": b"stale\n"})
        with self.assertRaises(RuntimeError) as caught:
            self.verify(fetch)
        message = str(caught.exception)
        self.assertIn("https://m.example.com/ does not serve what was built, after 3 tries over 12 s", message)
        self.assertIn("longer `verify_timeout`", message)
        stale, built = hashlib.sha256(b"stale\n").hexdigest(), hashlib.sha256(b'{"plugins": []}\n').hexdigest()
        self.assertIn(f"index.json: served sha256 {stale}, built {built}", message)
        self.assertIn("index.json.minisig: HTTP 404", message)
        self.assertEqual(len(self.slept), 2)

    def test_a_mismatch_shows_what_was_served_and_by_whom(self):
        # rs-rich-cli's docs: the runner was served an index.html nobody else
        # got, for the whole window. The failure now says what it was.
        def fetch(url):
            body = b"<!doctype html><title>Just a moment...</title>" if "index.json?" in url else b"sig\n"
            return 200, body, {"url": "http://m.example.com/index.json", "server": "cloudflare",
                               "cf-cache-status": "HIT", "age": "3600"}
        with self.assertRaises(RuntimeError) as caught:
            self.verify(fetch)
        message = str(caught.exception)
        self.assertIn("first bytes '<!doctype html><title>Just a moment...</title>'", message)
        self.assertIn("url: http://m.example.com/index.json; server: cloudflare; cf-cache-status: HIT; age: 3600",
                      message)
        self.assertNotIn("index.json.minisig", message, "a file that matched is not listed")

    def test_site_fetch_reports_the_final_address_and_serving_headers(self):
        import http.server
        import threading

        accepted = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                accepted.append(self.headers.get("Accept"))
                if self.path.startswith("/old"):
                    self.send_response(301)
                    self.send_header("Location", "/new?x=1")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Age", "42")
                self.send_header("X-Cache", "HIT")
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"served")

            def log_message(self, *args):
                pass
        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"
        with mock.patch.dict(os.environ, {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}):
            status, body, details = release.site_fetch(base + "/old")
        self.assertEqual((status, body), (200, b"served"))
        self.assertEqual(details["url"], base + "/new?x=1")
        self.assertEqual((details["age"], details["x-cache"], details["content-type"]), ("42", "HIT", "text/html"))
        self.assertEqual(accepted, ["*/*", "*/*"],
                         "an explicit Accept: Cloudflare Web Analytics injects its beacon into a request without one")

    def test_the_waits_back_off_and_add_up_to_the_timeout(self):
        self.assertEqual(release.verify_waits(60, 6, 6), [6] * 10)
        self.assertEqual(release.verify_waits(300, 5, 30), [5, 10, 20] + [30] * 8 + [25])
        self.assertEqual(sum(release.verify_waits(300, 5, 30)), 300)
        self.assertEqual(release.verify_waits(7, 5, 30), [5, 2], "the last wait is cut to the timeout")
        self.assertEqual(release.verify_waits(0, 5, 30), [], "0: a single try")

    def test_each_host_has_its_own_window(self):
        cloudflare = release.target_verify_waits({"kind": "cloudflare", "project": "p"})
        pages = release.target_verify_waits({"kind": "github-pages"})
        self.assertEqual(sum(cloudflare), 60, "Cloudflare keeps about a minute, 6 s apart")
        self.assertEqual(set(cloudflare), {6})
        self.assertEqual(sum(pages), 900, "Pages can take many minutes to switch to a new deploy")
        self.assertEqual(pages[0], 5)
        self.assertEqual(max(pages), 30)
        self.assertEqual(sum(release.target_verify_waits({"kind": "github-pages", "verify_timeout": 600})), 600)
        self.assertEqual(release.target_verify_waits({"kind": "cloudflare", "verify_timeout": 0}), [])

    def test_pages_switching_after_several_minutes_passes(self):
        # rs-rich-cli runs 46933297752 and 46935629640: Pages served the old
        # index.html for more than five minutes after deploy-pages succeeded,
        # and the new one within fifteen. Here it switches at ten minutes.
        clock = []

        def fetch(url):
            new = sum(clock) >= 600
            if "index.json.minisig" in url:
                return 200, b"sig\n" if new else b"old sig\n"
            return 200, b'{"plugins": []}\n' if new else b"old\n"
        said = []
        waits = release.target_verify_waits({"kind": "github-pages"})
        lines = release.verify_site(self.site, self.built, "https://m.example.com", fetch=fetch, waits=waits,
                                    sleep=clock.append, progress=said.append)
        self.assertEqual(len(lines), 2)
        self.assertGreaterEqual(sum(clock), 600)
        self.assertLess(sum(clock), 900)
        self.assertEqual(len(said), len(clock), "a line before each wait, so a long wait is not silent")
        self.assertIn("index.json, index.json.minisig not yet as built (try 1 of 33); trying again in 5 s", said[0])
        # The window Cloudflare keeps (about a minute) would have failed.
        clock.clear()
        with self.assertRaises(RuntimeError) as caught:
            release.verify_site(self.site, self.built, "https://m.example.com", fetch=fetch,
                                waits=release.target_verify_waits({"kind": "cloudflare", "project": "p"}),
                                sleep=clock.append)
        self.assertIn("after 11 tries over 60 s", str(caught.exception))

    def test_deploy_verifies_with_the_targets_window(self):
        target = {"kind": "cloudflare", "project": "p", "domain": "m.example.com", "verify_timeout": 30}
        site = release.Site("m", "site", verify=("index.json",), targets=(target,))
        seen = {}

        def verify_site(site, directory, url, waits, progress):
            seen.update(url=url, waits=waits)
            return []
        with mock.patch.object(release.Cloudflare, "deploy", return_value="https://m.example.com/"), \
                mock.patch.object(release, "verify_site", verify_site):
            release.deploy_site(site, target, self.built, self.built)
        self.assertEqual(seen, {"url": "https://m.example.com/", "waits": [6] * 5})

    def test_a_site_without_verify_files_says_so(self):
        site = release.Site("d", "site", targets=({"kind": "github-pages"},))
        self.assertEqual(release.verify_site(site, self.built, "https://x/", fetch=None),
                         ["site d: nothing to verify (no `verify:` files)"])


class WaitForArtifact(unittest.TestCase):
    """The wait before deploy-pages: rs-rich-cli run 46875432942 deployed one
    second after uploading, and deploy-pages found only the earlier artifact."""

    def setUp(self):
        self.slept, self.urls, self.timeouts, self.now = [], [], [], 0.0

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds

    def wait(self, answers, timeout=20, request_takes=0.0):
        answers = iter(answers)

        def fetch(url, timeout):
            self.urls.append(url)
            self.timeouts.append(timeout)
            self.now += request_takes
            return next(answers)
        return release.wait_for_artifact("github-pages", "o/r", "46875432942", "https://api.example.com/",
                                         fetch=fetch, timeout=timeout, delay=5, sleep=self.sleep,
                                         clock=lambda: self.now)

    def test_waits_until_the_run_lists_the_artifact(self):
        site_docs = {"name": "site-docs", "expired": False}
        listed, message = self.wait([(200, {"artifacts": [site_docs]}), (200, {"artifacts": [site_docs]}),
                                     (200, {"artifacts": [site_docs, {"name": "github-pages", "expired": False}]})])
        self.assertEqual((listed, message), (True, "run 46875432942 lists artifact github-pages (after 10 s)"))
        self.assertEqual(self.slept, [5, 5])
        self.assertEqual(self.urls[0], "https://api.example.com/repos/o/r/actions/runs/46875432942/artifacts"
                                       "?name=github-pages&per_page=100")

    def test_listed_at_once_does_not_wait(self):
        listed, _ = self.wait([(200, {"artifacts": [{"name": "github-pages"}]})])
        self.assertTrue(listed)
        self.assertEqual(self.slept, [])

    def test_gives_up_after_the_timeout_and_deploys_anyway(self):
        listed, message = self.wait([(200, {"artifacts": []})] * 3 + [(502, None)] * 2, timeout=12)
        self.assertFalse(listed)
        self.assertEqual(message, "artifact github-pages: HTTP 502 after 12 s; deploying anyway")
        self.assertEqual(self.slept, [5, 5, 2])

    def test_a_token_that_cannot_list_says_what_it_needs(self):
        listed, message = self.wait([(403, None)])
        self.assertFalse(listed)
        self.assertIn("the job needs `actions: read`", message)
        self.assertEqual(self.slept, [])

    def test_slow_requests_count_against_the_timeout(self):
        # Requests that take 29 s each: the wait still ends at its 120 s, not
        # after 25 requests and 845 s, and no request may outlast what is left.
        listed, message = self.wait([(502, None)] * 10, timeout=120, request_takes=29)
        self.assertFalse(listed)
        self.assertLessEqual(self.now, 120 + 30)
        self.assertEqual(len(self.urls), 4)
        self.assertTrue(all(1 <= t <= 30 for t in self.timeouts))
        self.assertIn("deploying anyway", message)

    def test_a_stalled_response_is_an_unsuccessful_fetch(self):
        with mock.patch.object(release, "urlopen", side_effect=TimeoutError("The read operation timed out")):
            self.assertEqual(release.artifacts_fetch("https://api.example.com/x", timeout=1), (0, None))

    def test_an_expired_artifact_of_that_name_is_not_it(self):
        listed, _ = self.wait([(200, {"artifacts": [{"name": "github-pages", "expired": True}]})] * 2, timeout=5)
        self.assertFalse(listed)


class Command(unittest.TestCase):
    """`release.py site ...` and `check` from the command line, in a scratch repository."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.repo = Path(self.dir.name)
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        (self.repo / "rab.yml").write_text(MARKETPLACE.replace(
            "python3 scripts/build_site.py --out _site",
            'mkdir -p "$OUT" && printf x > "$OUT/index.json" && printf y > "$OUT/index.json.minisig"'))

    def tearDown(self):
        self.dir.cleanup()

    def main(self, *argv, env=None):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(release, "root", return_value=self.repo), \
                mock.patch.dict(os.environ, env or {}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = release.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_check_plan_build_render(self):
        self.assertEqual(self.main("check")[:2], (0, "rab.yml matches the repository (no packages; sites: "
                                                     "marketplace).\n"))
        code, out, _ = self.main("site", "plan", "--site", "marketplace", "--target", "cloudflare")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["sites"][0]["targets"][0]["kind"], "cloudflare")
        output = self.repo / "github-output"
        code, out, _ = self.main("site", "build", "--site", "marketplace", env={"GITHUB_OUTPUT": str(output)})
        self.assertEqual(code, 0)
        self.assertIn(f"dir={self.repo / '_site'}", output.read_text())
        code, out, _ = self.main("site", "render", "--site", "marketplace", "--target", "cloudflare",
                                 "--dir", str(self.repo / "_site"))
        report = json.loads(out)
        self.assertEqual(report["wrote"], ["_headers"])
        self.assertEqual(json.loads(Path(report["wrangler-config"]).read_text())["name"], "rs-rich-marketplace")
        code, out, _ = self.main("site", "kind", "--site", "marketplace", "--target", "github-pages",
                                 env={"GITHUB_OUTPUT": str(output)})
        self.assertEqual(out, "github-pages\n")
        self.assertIn("kind=github-pages", output.read_text())

    def test_errors_name_the_fix(self):
        self.assertEqual(self.main("site", "plan", "--site", "nope")[2],
                         "error: rab.yml has no site 'nope' (its sites: marketplace)\n")
        # Without GITHUB_REPOSITORY (outside Actions) GitHub Pages has no address to derive; in Actions
        # it is always set, so clear it here or the test depends on where it runs.
        self.assertEqual(self.main("site", "verify", "--site", "marketplace", "--target", "github-pages",
                                   env={"GITHUB_REPOSITORY": ""})[2],
                         "error: site marketplace (github-pages): pass --url; the address is known only once "
                         "deployed\n")
        (self.repo / "rab.yml").write_text(site_yaml(targets=[{"kind": "s3"}]))
        code, _, err = self.main("check")
        self.assertEqual((code, err), (1, "site docs: unknown target kind 's3' (use cloudflare, github-pages)\n"))
        self.assertEqual(self.main("site", "wait-artifact", env={"GITHUB_REPOSITORY": "o/r", "GITHUB_RUN_ID": ""})[2],
                         "error: site wait-artifact runs in a workflow: GITHUB_RUN_ID not set\n")

    def test_verify_takes_the_targets_timeout_or_the_flag(self):
        (self.repo / "rab.yml").write_text(MARKETPLACE.replace("      - kind: github-pages\n",
                                                               "      - kind: github-pages\n        verify_timeout: 20\n"))
        built = self.repo / "_site"
        built.mkdir()
        (built / "index.json").write_text("x")
        (built / "index.json.minisig").write_text("y")
        seen = []

        def verify_site(site, directory, url, waits, progress):
            seen.append(waits)
            return ["ok"]
        with mock.patch.object(release, "verify_site", verify_site):
            args = ("site", "verify", "--site", "marketplace", "--target", "github-pages", "--url", "https://x/")
            self.assertEqual(self.main(*args)[:2], (0, "ok\n"))
            self.assertEqual(self.main(*args, "--timeout", "0")[0], 0)
            self.assertEqual(self.main(*args, "--timeout", "4000")[2],
                             "error: --timeout is whole seconds, 0 to 1800\n")
        self.assertEqual(seen, [[5, 10, 5], []])
        code, out, _ = self.main("site", "plan", "--site", "marketplace")
        timeouts = {t["name"]: t["verify_timeout"] for t in json.loads(out)["sites"][0]["targets"]}
        self.assertEqual(timeouts, {"cloudflare": 60, "github-pages": 20})


class Action(unittest.TestCase):
    def setUp(self):
        import yaml
        self.action = yaml.safe_load((KIT / "deploy-site" / "action.yml").read_text())

    def test_inputs_and_credentials_by_environment_only(self):
        self.assertEqual(set(self.action["inputs"]), {"site", "target", "dir", "verify", "cloudflare-api-token",
                                                      "cloudflare-account-id"})
        steps = self.action["runs"]["steps"]
        with_token = [s for s in steps if "cloudflare-api-token" in json.dumps(s)]
        self.assertEqual(len(with_token), 1, "only the deploy step sees the token")
        self.assertEqual(with_token[0]["env"]["CLOUDFLARE_API_TOKEN"], "${{ inputs.cloudflare-api-token }}")
        self.assertNotIn("inputs.cloudflare", with_token[0]["run"], "never on the command line")

    def test_wrangler_is_locked_at_the_pinned_version(self):
        package = json.loads((KIT / "deploy-site" / "package.json").read_text())
        lock = json.loads((KIT / "deploy-site" / "package-lock.json").read_text())
        self.assertEqual(package["dependencies"], {"wrangler": release.WRANGLER_VERSION}, "an exact version")
        self.assertEqual(lock["packages"][""]["dependencies"], package["dependencies"])
        self.assertEqual(lock["packages"]["node_modules/wrangler"]["version"], release.WRANGLER_VERSION)
        unlocked = [name for name, entry in lock["packages"].items()
                    if name and not entry.get("link") and not entry.get("integrity", "").startswith("sha512-")]
        self.assertEqual(unlocked, [], "every package carries its integrity hash")
        steps = self.action["runs"]["steps"]
        install = next(s["run"] for s in steps if "npm ci" in s.get("run", ""))
        self.assertIn("--ignore-scripts", install)
        self.assertIn('"$RUNNER_TEMP/rab-wrangler"', install, "never into the installed copy")
        deploy = next(s for s in steps if s.get("id") == "cloudflare")
        self.assertEqual(deploy["env"]["RAB_WRANGLER"], "${{ steps.wrangler.outputs.command }}")

    def test_pages_waits_for_the_artifact_then_tries_the_deploy_three_times(self):
        steps = self.action["runs"]["steps"]
        ids = [s.get("id") for s in steps]
        upload = next(i for i, s in enumerate(steps) if "upload-pages-artifact" in s.get("uses", ""))
        self.assertEqual(ids[upload + 1:upload + 7], ["artifact", "pages1", "retry1", "pages2", "retry2", "pages3"])
        wait = steps[upload + 1]
        self.assertIn("site wait-artifact --name github-pages", wait["run"])
        self.assertEqual(wait["env"], {"GITHUB_TOKEN": "${{ github.token }}"})
        deploys = [s for s in steps if "deploy-pages" in s.get("uses", "")]
        self.assertEqual(len({s["uses"] for s in deploys}), 1, "one pinned deploy-pages")
        self.assertEqual([s.get("continue-on-error", False) for s in deploys], [True, True, False],
                         "the last attempt fails the action")
        self.assertIn("steps.pages1.outcome == 'failure'", steps[upload + 3]["if"])
        self.assertIn("steps.pages1.outcome == 'failure'", steps[upload + 4]["if"])
        self.assertIn("steps.pages2.outcome == 'failure'", steps[upload + 5]["if"])
        self.assertIn("steps.pages2.outcome == 'failure'", steps[upload + 6]["if"])
        for retry, started in ((steps[upload + 3], "artifact"), (steps[upload + 5], "retry1")):
            self.assertEqual(retry["env"]["STARTED"], f"${{{{ steps.{started}.outputs.started }}}}")
            self.assertIn('-gt 120 ]', retry["run"], "a deploy that ran a while is not retried")
            self.assertIn('sleep "$PAUSE"', retry["run"])
        verify = next(s for s in steps if "site verify" in s.get("run", ""))
        for attempt in ("pages1", "pages2", "pages3"):
            self.assertIn(f"steps.{attempt}.outputs.page_url", verify["env"]["URL"])
            self.assertIn(f"steps.{attempt}.outputs.page_url", self.action["outputs"]["url"]["value"])

    def test_install_ships_it_and_vendored_checks_it(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            with contextlib.redirect_stdout(io.StringIO()):
                written = release.install(repo)
            for path in ("action.yml", "package.json", "package-lock.json"):
                self.assertIn(f".github/rab/deploy-site/{path}", written)
            self.assertNotIn(".github/workflows/sites.yml", written, "the sites template is copied by hand")
            self.assertEqual(release.vendored(repo), [])
            action = repo / ".github/rab/deploy-site/action.yml"
            action.write_text(action.read_text() + "# tweak\n")
            self.assertEqual(release.vendored(repo), [".github/rab/deploy-site/action.yml was edited; the kit's "
                                                      "files change only by installing again"])

    def test_the_template_uses_the_installed_action_with_least_privilege(self):
        import yaml
        workflow = yaml.safe_load((KIT / "templates" / "sites.yml").read_text())
        self.assertEqual(workflow["permissions"], {"contents": "read"})
        jobs = workflow["jobs"]
        self.assertEqual(jobs["deploy-cloudflare"]["permissions"], {"contents": "read"})
        self.assertEqual(jobs["deploy-pages"]["permissions"],
                         {"contents": "read", "actions": "read", "pages": "write", "id-token": "write"})
        self.assertEqual(jobs["deploy-pages"]["environment"]["name"], "github-pages")
        self.assertEqual(jobs["deploy-cloudflare"]["environment"]["name"], "cloudflare")
        for job in ("deploy-cloudflare", "deploy-pages"):
            self.assertIn("./.github/rab/deploy-site", [s.get("uses") for s in jobs[job]["steps"]])


if __name__ == "__main__":
    unittest.main()
