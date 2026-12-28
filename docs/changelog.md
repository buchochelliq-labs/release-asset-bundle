# Versions and changelog

## How rab is versioned

rab (release-kit until 1.7.0) is tagged `vX.Y.Z`:

- a **patch** (`v2.0.0` → `v2.0.1`) fixes a bug;
- a **minor** (`v2.0.x` → `v2.1.0`) adds something that existing
  `rab.yml` files and `release.yml` workflows keep working with;
- a **major** (`v3.0.0`) needs repositories to change their configuration or
  workflow. Each repository moves when it installs the new version.

**Versions have no gaps.** Each version is the next patch, minor or major after
the one before it (`v2.0.2` → `v2.0.3`, `v2.1.0` or `v3.0.0`), and every
version in this changelog is tagged. A fix to a version that is merged but not
yet tagged goes into that version (its `VERSION` and changelog entry), not a
new one. Changes merged after a release collect under **Unreleased**, and
`VERSION` stays at the last release; the maintainer decides when they ship and
with which number, the next one. A test checks this from v2.0.0 on.

`release.py --version` prints the version of the script (`rab 2.0.0`). An
installed copy records where it came from in `.github/rab/manifest.json`:

```json
{
  "source": "buchochelliq-labs/release-asset-bundle",
  "version": "v2.0.0",
  "commit": "874e21cbe8bdf07c9f1a613e116fbd7542950b41",
  "files": {
    ".github/rab/scripts/release.py": "<sha256>",
    "...": "..."
  }
}
```

`version` is `git describe --tags --match 'v[0-9]*' --always --dirty` of the checkout it was
installed from: `v2.0.0` from a tag, `v2.0.0-1-g874e21c` from a commit after
it, and one from a checkout with local edits ends in `-dirty`. `files` maps
every installed file to its SHA-256; `release.py vendored` compares against
it, and prints the version (`rab v2.0.0: the installed copy is unmodified.`).

Each release is published by rab itself, with the previous release
installed in rab's own repository: see [Releasing rab](releasing-rab.md).

To move a repository to a new version: pull the kit, check out the tag you
want, run `install`, and open a PR. `release.py status` says when a newer
release is out ([Updating rab](getting-started.md#updating-rab)). From release-kit 1.x, see
[Migrating from release-kit 1.x](migrating-to-rab.md).

## Changelog

### Unreleased

**Fixed: a registry whose reply stops halfway is asked again.** The checks
that a version is on its registry (`plan`, `tag`, the preflight and `verify`)
tried again when no connection was made, but a reply that timed out ended them
with a traceback. Both are now asked four times in all. A site check that a
host stops answering halfway is tried again too.

### v2.4.6

**publish-pypi: pypi-attestations 0.0.31 → 0.0.32**, in `publish-pypi/requirements.txt`.

**publish-pypi: docutils 0.23 → 0.23.1**, which fixes two advisories: unescaped
image alt text in its HTML writers and TeX injection in its LaTeX writer. twine
brings docutils in through `readme-renderer`. Nothing else moves in
`requirements.txt` (`--exclude-newer 2026-12-02`). Reinstall rab to pick both up.

### v2.4.5

**Added: rab releases itself with rab.** rab's repository declares a `rab`
package in `rab.yml` (GitHub Releases, record tag `vX.Y.Z`, release tag
`release-X.Y.Z`, the version in a new `pyproject.toml` that a test keeps equal
to `VERSION`), has the previous release installed in `.github/rab/`, and a
`release.yml` from the template that publishes each release's GitHub release
with its changelog section as notes, a source tarball (`rab-X.Y.Z.tar.gz`),
`SHA256SUMS` and build provenance. `ci.yml` can be called on a commit
(`workflow_call` with `ref`) and checks the installed copy. Nothing changes
for repositories that use rab. See [Releasing rab](releasing-rab.md).

**Fixed: `install` records the `vX.Y.Z` tag, not the release tag beside
it.** The installed copy's version is `git describe` of the kit's checkout,
which named whichever tag on the commit was newest; now that each rab release
also has a `release-X.Y.Z` tag on its commit, only `v*` tags are considered,
so `manifest.json` and `release.py status` keep saying `vX.Y.Z`.

**Fixed: a release with one build artifact failed to publish.**
`actions/download-artifact` extracts a lone matching artifact straight into
`dist/`, not `dist/<name>/` as it does for several, so `publish-github` (and
`publish-pypi`, `publish-vscode` and the record) found no
`dist/release--<package>--*/` and stopped: rab's own first release run of
v2.4.5 did, and published nothing. The template's `release.yml` now follows each `release--*` download with
a step that moves a lone artifact into a directory of the one selected
package that builds (crates.io and npm publish from source), from the gate's
selection: no new permissions. A repository installed from an earlier rab
adds the same step to its own `release.yml`; one that always builds two or
more artifacts is unaffected.

### v2.4.4

**Fixed: `verify` failed on sites behind Cloudflare Web Analytics.** A fetch
sent no `Accept` header, which Cloudflare treats as a browser's: Web Analytics
then adds its beacon `<script>` to an HTML page, so the `index.html` served
differed from the one built on every try. `verify` now asks for `*/*` and gets
the page as deployed.

**Corrected: v2.4.2's and v2.4.3's explanations.** This was the cause of
rs-rich-cli's failing docs `verify`, on both its GitHub Pages and its
Cloudflare target, not caching, how long Pages takes to switch, or what
GitHub's runners are served: v2.4.3's details showed the served page was the
built one with the beacon after it. Any client that sends no `Accept` got the
same page.

### v2.4.3

**Added: `verify` says what was served when it differs.** Each file that
still differs is listed with its first bytes, the address the request ended
at after redirects, and the response's serving and caching headers (`server`,
`via`, `age`, `cache-control`, `x-cache`, `x-served-by`, `cf-cache-status`,
`cf-ray`, `x-github-request-id`, `last-modified`, `content-type`,
`location`).

**Corrected: v2.4.2's explanation.** The longer GitHub Pages window did not fix
rs-rich-cli's failing docs `verify`: its runner was served the same old
`index.html` for all 900 seconds while every other client got the new one, so
the cause is what the runner is served, not how long Pages takes to switch.
The cache-busting query does not help on Pages either: its CDN answered
differently-queried requests with one cached response. This version's
details are there to find out what the runner gets.

### v2.4.2

**Fixed: GitHub Pages deploys failed `verify` while Pages was still switching.**
After `deploy-pages` reported success, rs-rich-cli's docs kept serving the old
`index.html` for more than five minutes, past the cache-busting query (the CDN
reported a miss: Pages' own servers had not switched yet), and served the new
one within fifteen. The five-minute window failed both deploys of the day
although the site was right minutes later. GitHub Pages' default
`verify_timeout` is now 900 seconds (33 tries, still backing off to 30 s apart);
a target's own `verify_timeout` still replaces it, up to 1800.

### v2.4.1

**Fixed: `deploy-site` failed GitHub Pages deploys on timing.** Two
consecutive docs deploys from rs-rich-cli (on v2.4.0) failed, each in a
different step:

- `deploy-pages` ran one second after `upload-pages-artifact` and did not
  find the artifact yet (*No artifacts named "github-pages" were found for
  this workflow run*). The action now waits until the run lists the artifact
  (the new `site wait-artifact`, with `actions: read`; without it, a warning
  and no wait; its 120-second budget includes the time requests take, and a
  stalled response only ends the wait early), and runs `deploy-pages` up to three times, 20 then 30 seconds
  apart, when an attempt fails quickly as that lookup does. An attempt that
  fails after two minutes is not retried.
- `site verify` gave up after a minute while Pages still served the previous
  build. Verification now waits per host: GitHub Pages up to 300 seconds,
  backing off from 5 to 30 seconds between tries; Cloudflare keeps about a
  minute, 6 seconds apart. A target's new `verify_timeout` (0 to 1800
  seconds) replaces its host's window, and `check` validates it; `site plan`
  shows each target's window and `site verify --timeout` sets it for one run.
  Each wait is announced in the log.

`templates/sites.yml` and rab's own `docs.yml` give the Pages job
`actions: read`; a copied `sites.yml` should add it (without it the deploy
still retries). See [Sites](sites.md#github-pages).

**Signed indexes: `indexes:` in `rab.yml` and `release.py index` (#35).** A
signed index (a plugin marketplace's `index.json`, say) is built, given the
next serial (rollback protection) and a new expiry (freeze protection),
signed with minisign and verified against a key chain of generations
(`keys/keys-N.json`, each rotation signed by the backup key), in exactly the
rs-rich marketplace's formats, so its clients need no change. `index
check|status|verify` verify the chain and the index in pure Python (nothing
to install); `index sign` takes the key and its password from
`RAB_MINISIGN_KEY` and `RAB_MINISIGN_PASSWORD` only, keeps them out of the
build, never prints them and refuses a key not encrypted with a password; the
signer is an adapter, so cosign can follow. `index rotate` writes the next
generation and how to sign it offline. A new `sign-index` action and a
`sign-index.yml` template (installed when `rab.yml` declares an index) sign
when due (`resign_every`, a changed build, or `warn_before`), in a protected
environment; first `index cancel-stale` cancels older runs stuck waiting for
approval (or says the token cannot), and on the schedule `index alert` keeps
one issue open while the live index is within `warn_before` of expiring or
does not verify, closing it once a fresh one is live. A `rab.yml` may now
declare only indexes (or sites). `deploy:` names sites from `sites:`; `index
deploy` deploys each Cloudflare target with `site`'s `deploy_site` (built,
rendered, deployed, verified) and leaves a GitHub Pages target to its own
Pages workflow. See
[Signed indexes](indexes.md), with the threat model.

**Security: the kit's locked tools move past six advisories.** Repositories
that install rab saw these as high-severity Dependabot alerts on
`.github/rab/`. `publish-pypi/requirements.txt` is compiled again with
`--exclude-newer 2026-11-22`: dnspython 2.9.0 → 2.9.2 (GHSA-vvf4-9x63-8xvv,
CVE-2026-128089); pyasn1 0.6.4 (GHSA-2qm8-x737-gmw5, GHSA-fm9c-5rcf-2q5p,
GHSA-mm57-4v3p-rchx, GHSA-9m75-vc3g-4x39) is no longer installed, as
pypi-attestations 0.0.31 does its ASN.1 with `cryptography`; pypi-attestations
0.0.30 → 0.0.31 and sigstore 4.5.1 → 4.6.0. `deploy-site/package-lock.json`
takes ws 8.21.0 → 8.23.1 (GHSA-37g9-w4hg-h9qr) through an npm `overrides`
entry, since every wrangler up to 4.170.0 has a miniflare that pins ws 8.21.0;
wrangler stays 4.169.1. Nothing else changes; reinstall rab to pick them up.

### v2.4.0

**`sites:` deploys static sites to several hosts from one descriptor.** A
`rab.yml` can now declare static sites (`name`, `root`, an optional `build`,
a host-neutral `cache` and `headers` policy, `verify` files, and `targets`),
and may have `sites:` without `packages:`. `check` validates them: unique
names, known target kinds and their fields, path patterns, cache values,
overlapping rules that would set one header twice, and no credentials in the
file. `release.py site plan|build|render|deploy|verify` renders each host's
files, deploys and fetches the `verify` files back, comparing their SHA-256
with the build; a build missing a `verify` file is refused by `render`, before
any host uploads it. Two hosts: **Cloudflare** (an assets-only Worker deployed with
wrangler 4.169.1, on a Custom Domain or its workers.dev URL,
`cache` and `headers` written to `_headers`; the action installs wrangler from
`deploy-site/package-lock.json`, every dependency integrity-locked, with
`npm ci --ignore-scripts`; `CLOUDFLARE_API_TOKEN` and
`CLOUDFLARE_ACCOUNT_ID` from the environment only) and **GitHub Pages**
(`actions/upload-pages-artifact` and `actions/deploy-pages`; Pages ignores
`cache` and `headers`). The new `deploy-site` action is installed with the
others, and `templates/sites.yml` shows a deploy job per host, each in its own
environment with the least permissions it needs. Each host is one class in
`SITE_HOSTS`, so another (Fastly, S3, Bunny) adds without changing the
descriptor. Existing `rab.yml` files and workflows are unchanged. See
[Sites](sites.md).

rab's own documentation is now deployed this way: rab's `rab.yml` declares the
`docs` site (no packages), and `docs.yml` builds it with `site build` and
deploys it with `deploy-site`, which checks that Pages serves the built
`index.html` and `sites/index.html`.

**Dependabot stays off the installed copy; rab's pins are updated here (#37).**
Dependabot opened pull requests against `.github/rab/` in repositories that
install rab (its hashed `publish-pypi/requirements.txt`, for one), and they
could never pass `vendored`. `install` now adds Dependabot's `exclude-paths`
for `.github/rab/**` (and `.github/workflows/rab-build.yml`) to the
`github-actions`, `pip` and `npm` (for `deploy-site`'s wrangler lockfile)
entries of `.github/dependabot.yml`, editing it line
by line and keeping its comments and other entries, or writes a minimal one
when there is none. `check` warns when a configuration would still scan the
copy. rab's own Dependabot now also lists `publish-homebrew`,
`publish-chocolatey`, `deploy-site` and `publish-pypi`'s requirements, and a test keeps the
list complete. `status` starts with whether the installed copy is behind rab's
latest release and which of its files differ (two unauthenticated GitHub API
requests; `--offline` skips them). `templates/rab-update.yml` is an optional
workflow that installs the latest release on a branch and opens one pull
request. See [Updating rab](getting-started.md#updating-rab).

**Fixed: `status`, `check` and the other commands that read `rab.yml` ended in
a Python traceback in a repository without one** (an install not yet
configured). They now say there is no `rab.yml` and point to Getting started.

### v2.3.0

**`estate` releases packages of several repositories from one manifest.**
`release.py estate check|pin|plan|release|repositories` is IntentumDiff's
release orchestrator, moved here from `intentumdiff-release`'s
`orchestrate.py` so the release logic lives in one place (#33). It reads a
JSON manifest (`release.json`, `--manifest`) of packages in order, each pinned
to a release-branch CI run: `pypi-wheels` pins four platform wheels checked
against GitHub's digest and the run's own evidence; `vsix` pins the VSIX and
the same run's release media, whose images must match their manifest.
`release` tags each package (annotated, ending `Release-Orchestrator: <run
URL>`), dispatches its own `publish.yml` with every pin as an input, waits,
and checks PyPI or Open VSX serves the pinned bytes. Behaviour is unchanged
from the orchestrator that shipped intentumdiff-python 0.0.3b2. rab now ships
the release-mode step package workflows embed
(`.github/rab/estate/release_mode_step.sh`); `plan` and `release` refuse a
package whose copy differs, and `estate step --workflow FILE` writes it. The
commands read the token every rab command reads (`GH_TOKEN`, else `gh auth
token`) and need no PyYAML. See [Estate releases](estate.md).

### v2.2.0

**`pin` writes `ci-artifact` pins from a CI run.** `release.py pin --run ID`
finds each `ci-artifact`'s artifact in a successful run by its new optional
`name` (a glob of the Actions artifact's name). It downloads the archive and
checks it as the release run will: exactly one unexpired match, the SHA-256
GitHub records, and members that carry exactly the package's version. Then it
rewrites only the `artifact:` and `sha256:` values in `rab.yml`, keeping
comments and layout. It warns when the commit you are on could not be tagged
for that run. Hand-copied ids and checksums are why IntentumDiff's 0.0.3
publish first failed, on a wheel list a shell had stripped of its quotes;
`pin` leaves nothing to paste. A `ci-artifact` with a `name` is also refused
at release time if its pinned artifact is named otherwise. `--dry-run` checks
without writing; `--package` pins one package. Without `GH_TOKEN`, the token
comes from `gh auth token`.

### v2.1.2

**Fixed: `check` on Windows refused every crate's embeds.** `cargo package
--list` prints paths with backslashes there (`src\figlet.rs`), and the embed
check read them as POSIX paths, so an embed beside its source
(`include_str!("../fonts/standard.flf")`) looked outside the crate, a
packaged file (`assets/cat.gif`) looked missing, and `examples\` sources
were scanned though `cargo publish` does not build them. The list is now
read with either separator, one path a line. Found running rs-rich-cli's
0.0.26 `check` on Windows; Linux and macOS were not affected.

### v2.1.1

**Fixed: the release record gave a crate the files of a same-named
package.** Build artifacts are named `release--<slug>--<job>`, without the
registry, so in rs-rich-cli's 0.0.25 record the crates.io `rs-rich` listed
the PyPI `rs-rich` wheels. A package with no `artifacts` builds nothing, so
its record now lists no files. Two packages of one name that both build
artifacts still share a slug; give one of them a different name.

### v2.1.0

**Fixed: `tag` could not finish a release whose tagged files fail `check`.**
Without `--commit`, `tag` goes back to the commit a release is tagged at and
checks that commit's `rab.yml`. When a later commit has the fix
(open-data-suite's 0.1.3, tagged before its crate order was fixed), `tag`
failed with only the old commit's errors. Now, when `HEAD` is on the default
branch, descends from the tagged commit, names the same release and passes
`check`, `tag` finishes the release from `HEAD` (as `--commit HEAD` would:
only while the run at the tagged commit has stopped, and only when every
package ships the same files). Otherwise the error names the command:
`release.py tag --commit <HEAD>`.

**Added: carry a stopped release to a later commit.** A re-run of a release
that published part of itself ran on the tagged commit, with that commit's
kit and `rab.yml`, so a bug in the release tooling failed the same way every
time. open-data-suite's v0.1.3 published its GitHub release and four crates,
then stopped on three tooling bugs fixed only on later commits. Now
`tag --commit <sha>` carries such a release once its run has ended: published
packages keep their records and their Homebrew and Chocolatey channels are
finished from `<sha>`; unpublished packages are tagged there. It applies only
when `<sha>` descends from the tagged commit and ships the same files for every
package (the split check), and never while the run is live. The release tag
records `Carried-from:`, and the gate checks it. If the carried run fails too
(a channel, say), `tag` again, with or without `--commit`, finishes the
release from the commit it was carried to. See
[recovery](recovery.md#case-2-the-run-published-part-of-the-release).

**Fixed: `check` missed a crate listed before one it dev-depends on.** Cargo
keeps a dev-dependency that has a `version` (directly or through
`workspace = true`) in the published manifest, so crates.io must already have
it. `check` counted only normal and build dependencies, and the combined
`cargo publish --dry-run` uses a local registry holding every crate, so
open-data-suite's v0.1.3 release passed both, then stopped after four crates:
`ods-health` dev-depends on `ods-provider-fake`, which `rab.yml` listed later.
`check` now counts `[dev-dependencies]` (and `[target.*.dev-dependencies]`)
that carry a version; a path-only one is stripped by cargo and still does not
count.

### v2.0.2

**Fixed: `publish-chocolatey` failed on Windows before packing.** Its bash
step read `jq`'s output, and on Windows `jq` ends each line with CRLF; bash
kept the `\r`, so open-data-suite's v0.1.3 release read the package slug as
`ods\r` and `gh release download` could not create the directory
(`The filename, directory name, or volume label syntax is incorrect`).
The step now strips carriage returns from everything `jq` prints, which also
keeps them out of the package's `test` command. A test runs the step under bash
with a `jq` that writes CRLF.

### v2.0.1

**Fixed: `publish-pypi` uploaded nothing.** It ran
`pypa/gh-action-pypi-publish`, which runs a Docker image it names from the
calling action's repository and ref. Nested in rab's composite action those
are not set, so it fell back to the release's own repository and tag:
rs-rich-cli's first rab release ran `docker run …
ghcr.io/buchochelliq-labs/rs-rich-cli:release-0.0.25` and was `denied`. pypa
documents that the action does not work from a composite action (called
directly from a job, as rs-rich-cli's old workflow did, it works).

`publish-pypi` now does the upload itself, with no Docker action: it
installs twine 7.0.0 and pypi-attestations 0.0.30 into a virtualenv from its
new `requirements.txt` (`pip install --require-hashes`, every package pinned
with its hashes), and runs the new `release.py pypi-upload`. That exchanges
the job's OIDC token for a short-lived PyPI token as
[PyPI documents](https://docs.pypi.org/trusted-publishers/using-a-publisher/)
(`/_/oidc/audience`, GitHub's OIDC token, `/_/oidc/mint-token`), masks it,
signs PEP 740 attestations with `pypi-attestations sign`, prints each file's
digests, and runs `twine upload --attestations`. A refused exchange shows
PyPI's reasons and the token's claims. Attestations are kept, as the pypa
action made them; the new `attestations: "false"` input turns them off. The
trusted publisher on PyPI does not change. See [PyPI](registries/pypi.md#publish).

A test now refuses a Docker-based action (`docker://`,
`pypa/gh-action-pypi-publish`) in any rab composite, and any third-party
action there that has not been read at its pinned commit. The others were
read: `actions/setup-python`, `actions/setup-node` and `PyO3/maturin-action`
are Node actions (maturin-action's manylinux images are named from its
inputs), `dtolnay/rust-toolchain` is a composite of shell steps, and
`actions/attest-build-provenance` is a composite around the Node action
`actions/attest`; none reads `github.action_repository` or `action_ref`.

**To pick it up**, install v2.0.1 (`release.yml` does not change: `install`
adds `.github/rab/publish-pypi/requirements.txt`). A release whose
`publish-pypi` job failed this way published nothing on PyPI: after
installing, run `release.py tag` again and the new run publishes only PyPI.

### v2.0.0

**release-kit is now rab, the Release Asset Bundle** (BAB, after its
[mascot](mascot.md)), at
[`buchochelliq-labs/release-asset-bundle`](https://github.com/buchochelliq-labs/release-asset-bundle).
This major version renames what repositories keep on disk, and gathers
everything since 1.7.0: Open VSX checked like the Marketplace, a
machine-readable release record, a retry policy per channel with `tag`
finishing Homebrew and Chocolatey, crates.io pre-checks in `check`, release
builds from a record tag with no caches, and a rejected Chocolatey version as
a terminal state. **Repositories must copy template changes into their
`release.yml`**: see [Migrating from release-kit 1.x](migrating-to-rab.md).

**The rename.** The configuration is `rab.yml` (was `rab.yml`), the
installed copy is `.github/rab/` (was `.github/release-kit/`), the build
workflow is `.github/workflows/rab-build.yml` (was `release-kit-build.yml`),
and `RAB_OFFLINE` replaces `RELEASE_KIT_OFFLINE`. The script keeps its name:
`python3 .github/rab/scripts/release.py`. `install` writes the new names and
migrates a 1.x layout: it moves `rab.yml` to `rab.yml` (`git mv` when
tracked), removes the old copy and build workflow, rewrites the old paths in
the repository's workflows, and prints each change. Until rab 3.0.0 the old
names still work with a warning: every command reads `rab.yml`, else
`rab.yml` (and refuses when both exist), `vendored` accepts a copy at
`.github/release-kit/`, and `RELEASE_KIT_OFFLINE` is read when `RAB_OFFLINE`
is unset. The actions are named `rab: …`, the build workflow `rab build`, and
`release.py --version` prints the version. The release record's schema keeps
`schema_version: 1`; its `$id` moves to the new site.

**A rejected Chocolatey version is terminal.** The community repository keeps
a rejected version and refuses every push of it, while a version still in
moderation can be pushed again. So `rejected` is now neither done nor due:
the gate does not select it, `tag` does not retry or wait for it and notes
`chocolatey of <package> is rejected: publish a new version; not retried`,
and `status` shows `rejected: publish a new version`. Fix the package and
release a new version. See [the retry policy](recovery.md#what-each-channel-allows-again-the-retry-policy).

**Open VSX is checked like the Marketplace.** A `vscode` package takes
`open-vsx: true`: Open VSX is then part of its publication. The version is
due until both registries have it, `preflight` skips the registry that
already has it (so a re-run uploads only the missing one) and refuses an
Open VSX upload without a token, and `verify` waits for
`open-vsx.org/api/<publisher>/<name>/<version>` too. Add `open-vsx: true` to
a package published to Open VSX: without it, the upload still happens when
`OVSX_PAT` is set, with a warning, but is not checked.

**A machine-readable release record.** Every release run uploads the artifact
`release-record`, holding `release-record.json`: the release, its tag and
commit, the run, each job's result, and every package's outcome
(`published`, `already-published`, `failed`, `skipped` or `unknown`), its
registry URL and the SHA-256 of the files built for it, with an overall
`result` (`complete`, `partial`, `nothing-published`). A `vscode` package
with `open-vsx: true` counts as published only on both registries, and also
gets `open_vsx_url`. A `github` package's due Homebrew and Chocolatey jobs
count toward `result`; one selected only to finish them is
`already-published` with those jobs' results in `channels`. A coordinator
releasing a project across repositories downloads it with `gh run download
<run> -n release-record`. A new last job in the template, `record`, writes it
with the new `release.py record` command, even when publishing fails, with no
new permissions. The record is versioned (`schema_version: 1`), and its JSON
Schema is published as
[`release-record.schema.json`](release-record.schema.json). **Installed
repositories must add the `record` job to their `release.yml`**: `install`
does not change an existing one. Copy it from `templates/release.yml`. See
[The release record](release-record.md).

**Retry policy per channel; `tag` finishes Homebrew and Chocolatey.** Each
channel has a retry policy defined by rab: `once` for crates.io, PyPI,
npm and the VS Code Marketplace, `finish` for GitHub Releases, `idempotent`
for a Homebrew tap and `until-accepted` for Chocolatey. The derived channels
now have a state, read live: Homebrew is done when the tap's default branch
has the formula at the version or a pull request from `<name>-<version>` is
open; Chocolatey when the community API lists the version or it is in
moderation. When a `github` package is published but one of its channels is
not done, `tag` goes back to its commit (`finish <tag>`) and pushes the
release tag again, and the gate selects the package for that channel only:
each selection entry gains `channels`, the gate's `github` flag is false for
it, and `homebrew`/`chocolatey` are true only when that channel is due. `tag`
also waits briefly for a release's channels and names any not done.
`status` prints each channel's policy and state. **Update an installed
`release.yml`:** give `publish-homebrew` and `publish-chocolatey` `needs:
[gate, ci, build, publish-github]` and let them run when `publish-github` was
skipped because nothing was due on GitHub (copy the two `if:` conditions from
`templates/release.yml`); without that, a run that only finishes a channel
publishes nothing. A `choco push` refused because the community repository
already has the version ("already exists and cannot be modified") counts as
pushed, unless the version was rejected. See [the retry policy](recovery.md#what-each-channel-allows-again-the-retry-policy).

**Catch a crate crates.io would refuse at `check`.** For every crates.io
package, `release.py check` reads the manifests with `cargo metadata` and
refuses `publish = false` (or other registries only), `git` or `path`
dependencies without a `version`, dependencies from other registries, a
dependency that publishing would take from crates.io when crates.io has no
matching version (unless this release publishes it first), a name someone else
owns (from the public owners API), a failing `cargo package --list`, and
`include_str!`-style embeds the package does not carry. Each message names the
fix. It warns about library crates in the workspace that `rab.yml`
publishes nowhere. `check --offline` (or `RAB_OFFLINE=1`) skips the
questions to crates.io; `check --publish-dry-run` runs
`cargo publish --dry-run` over the crates, for CI. `preflight --registry
crates.io` runs the same checks on the selected crates. New page:
[Publishing to crates.io](registries/publishing-to-crates-io.md). In a
Rust repository, `check` now runs cargo and asks crates.io (about one
request a second); without cargo it warns and skips these checks.

**Release builds check out a record tag and write no caches.** The build
workflow's `plan` and `build` jobs check out a record tag the gate checked
(`refs/tags/<name>-v<version>`) instead of the bare `sha`, and stop before
anything from the checkout runs unless the tag still names `sha`, so a tag
moved during the run builds nothing; the `record` job checks its release
tag against `sha` the same way. Every `actions/setup-node` in the kit
and the template sets `package-manager-cache: false`, which setup-node
otherwise turns on by itself when `package.json` names npm as its
`packageManager`, and `PyO3/maturin-action` sets `sccache: "false"`: a run
dispatched from `main` shares the default branch's cache, and a release run
adds nothing to it. GitHub CodeQL's
`actions/cache-poisoning/poisonable-step` alerts on an installed copy (a
checkout of `inputs.sha` followed by the `plan` and `build` actions) go
away. Install the new version; `release.yml` needs no change, except to add
`package-manager-cache: false` to the `setup-node` steps of an installed
`publish-npm` or `publish-vscode` job. See
[No caches](workflow.md#no-caches).

### v1.2.0 to v1.7.0

These shipped across v1.2.0 to v1.7.0 and are recorded together, with
release-kit's names (`release-kit.yml`, `.github/release-kit/`).

**Promote reviewed CI artifacts.** A new artifact kind, `ci-artifact`,
publishes the files of a pinned GitHub Actions artifact unchanged instead of
building them again: for releases that must ship exactly the bytes CI built
and tested. The archive's SHA-256 is pinned, an expired artifact is refused,
and the tagged commit must be the commit that built it or a descendant that
changes only `release-kit.yml`, the pin itself (rule 4). Promoted files must
carry exactly the package's version. The build workflow and the template's
`build` job gain `actions: read`; add it to the `build` job of an installed
`release.yml` to use this kind.

**GitHub releases are drafts until complete.** `publish-github` creates the
release as a draft, uploads and checks every file, then publishes it. A
draft does not count as published, so a run that stopped halfway is
finished by the next one instead of leaving an incomplete public release.

**Commands run in bash on Windows.** `prepare`, `test`, `command` and
`notes` run as `bash -c <command>`. They used `shell=True` with bash as the
executable, which on Windows still builds `<shell> /c "..."`, so they
failed on Windows runners.

**GitHub release options.** A `github` package takes `notes` (a command
whose output is the release's notes, for example a CHANGELOG section;
otherwise GitHub generates them), `checksums` (one `SHA256SUMS`-style file
over every asset, uploaded and checked with them) and `attest: true` (build
provenance attestations for every asset). The template's `publish-github`
job gains `id-token: write` and `attestations: write`; add them to an
installed `release.yml` to use `attest`.

**Homebrew and Chocolatey.** A `github` package takes `homebrew` (a
formula rendered from a template and the release's checksums, attached to the
release and proposed to a tap as a pull request) and `chocolatey` (a package
rendered from a directory of templates, installed and tested on Windows, then
pushed). The template gains the `publish-homebrew` and `publish-chocolatey`
jobs, the gate the `homebrew` and `chocolatey` outputs, and `release.py` the
`render` and `homebrew-tap` commands.

**`prepare`.** Every artifact kind takes a `prepare` command, run in the
build job before anything is built (for `maturin`, before maturin-action):
generated files the build ships, or tools it needs.

**musl targets.** `x86_64-unknown-linux-musl` and
`aarch64-unknown-linux-musl` have default runners, and a `rust-binary` musl
build installs `musl-tools` so C dependencies link statically.

**maturin from a workspace.** A `pyproject.toml` with `dynamic =
["version"]` takes its version from the crate maturin builds (in PEP 440
form). When `[tool.maturin] manifest-path` names the crate, maturin runs in
the `pyproject.toml`'s directory and finds it. Wheels build with `--locked`.

**New crates and crates.io's rate limit.** New crates publish one at a time;
a `429` for too many new crates waits until the time crates.io names, then
tries again.

**crates.io first versions.** `preflight --registry crates.io` now says which
selected crates do not exist yet, as the outputs `new_crates`, `new_crate` and
`existing_crate`. The new `release.py publish-crates` dry-runs every selected
crate, then publishes each consecutive run of crates that share a credential,
in order: the Trusted Publishing token for crates already on crates.io, and
the `crates-io` environment's `CARGO_REGISTRY_TOKEN` secret for a crate's
first version. It refuses before uploading anything if a needed token is
missing. The template requests a Trusted Publishing token only when an
existing crate is selected, and passes the secret only when a new one is.

**Tag ownership.** A package tag already on the remote at another commit must
be that package's own record, whose message starts
`<name> <version> (<registry>)`. Otherwise `tag` and the gate refuse, and say
how to fix it: a tag format of its own (for example `tag: "python-v{version}"`
for a PyPI package named like a crate), or a version bump. A tag on a commit
with no `release-kit.yml`, from before the repository adopted release-kit, is
refused with an explanation instead of a git error.

**Pinned actions.** Every third-party action in the kit and the template is
pinned to a commit SHA with its version in a comment. A test refuses an
unpinned `uses:`, and Dependabot keeps the pins current.

**Consumer checks.** The new `release.py consume` uses each published package
as a stranger would, from the registry with no credentials: `cargo install`
or a consumer crate for crates.io, `pip install` into a new virtualenv for
PyPI, and `npm view` for npm. Each attempt is retried while a registry's index
catches up. The crates.io and PyPI publish actions run it after `verify`.

**Verify-only runs.** The release workflow's manual dispatch has a
`verify_only` input. The gate (`gate --verify-only`) then selects the
release's published packages, the build is skipped, and each publish action
(with its new `verify-only` input) only verifies.

**Artifact tests.** Every artifact kind takes a `test`: a command, or
`{run, targets}` to run it on some targets only. It runs in the build job on
the files just built, with `DIST`, `FILES`, `VERSION`, `PACKAGE` and `TARGET`
set, before anything can publish them.

**Waiting.** `tag --timeout` defaults to 10800 seconds (three hours). When it
stops while the run is still live, it names the run; running `tag` again keeps
waiting and changes nothing while the run is live.

**Every publish job waits for the build.** `publish-crates` and `publish-npm`
now need `build` too, so a release whose artifacts fail to build or fail their
`test` publishes nothing anywhere. `publish-npm` runs `consume` after a normal
upload, and once in a verify-only run. `check` refuses `test.targets` on kinds
that are not built per target, where it could never match.

**Documentation.** This site, built with Zensical from `mkdocs.yml` and
published to GitHub Pages by `.github/workflows/docs.yml`. The README is now a
short summary that links here, and no longer claims the repository is
private.

### v1.1.0

**Installed copies.** Repositories use the kit as a copy under
`.github/release-kit/`, written by `release.py install` with a
`manifest.json` of checksums, plus `.github/workflows/release-kit-build.yml`
and a starter `release.yml`. `release.py vendored` fails CI when the copy is
edited.

### v1.0.0

**The release standard.** `release-kit.yml` declares each package, its
registry, manifest, version and the artifacts it is built into; `release.py`
checks, syncs, tags, gates, plans, builds, preflights and verifies; composite
actions and a build workflow publish to GitHub Releases, crates.io, PyPI, npm
and the VS Code Marketplace.
