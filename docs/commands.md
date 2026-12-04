# Commands

`release.py` is one script with subcommands. Run it from anywhere inside the
repository (it works from the repository root, found with
`git rev-parse --show-toplevel`):

```sh
python3 .github/rab/scripts/release.py <command> [options]
```

It needs Python 3.11 or newer, git and PyYAML. It exits 0 on success and 1 on
any refusal, printing `error: <reason>` to standard error.

`release.py --version` prints the kit's version (`rab 2.0.0`).

It reads the release configuration from `rab.yml`. Until rab 3.0.0, a
repository still on release-kit 1.x's name is read from `release-kit.yml`,
with a warning naming `rab.yml`; when both files exist, every command refuses
until one is deleted. Likewise `RELEASE_KIT_OFFLINE` is read when
`RAB_OFFLINE` is unset, with a warning.

People run the [person commands](#person-commands). The release workflow runs
the [CI commands](#ci-commands); you can run them by hand to see what a run
would do.

## Person commands

### `check`

```sh
release.py check [--offline] [--publish-dry-run]
```

Checks `rab.yml` against the repository's manifests: versions,
names, tag formats, dependency order and artifacts. The full list is in the
[reference](configuration.md#what-check-refuses). On success it prints
`rab.yml matches the repository (release 0.1.0).`; otherwise it prints
one problem per line and exits 1. Run it in CI.

For crates.io packages, it then checks what `cargo publish` would refuse:
manifests, dependencies, who owns the name, and what each package carries
(see [Publishing to crates.io](registries/publishing-to-crates-io.md)). It
also warns, on lines starting `warning:`, about library crates in the
workspace that `rab.yml` does not publish. Warnings do not fail it.

With an installed copy, it also warns when `.github/dependabot.yml` would
scan it: a `github-actions` or `pip` entry whose `exclude-paths` lacks
`.github/rab/**` (and, for `github-actions`, `.github/workflows/rab-build.yml`),
one that names a directory inside `.github/rab/`, or a `directories` glob
that reaches into it. Patterns are checked both relative to the repository
root and relative to the entry's directory. `install` adds the paths;
see [Updating rab](getting-started.md#updating-rab).

| Option | Meaning |
|---|---|
| `--offline` | Skip the checks that ask crates.io. `RAB_OFFLINE=1` does the same. |
| `--publish-dry-run` | Also run `cargo publish --dry-run --locked` over every crates.io package. This builds them, so use it in CI. |

### `sync`

```sh
release.py sync
```

After you bump versions in the manifests, rewrites each package's `version:`
line in `rab.yml` to match, quoted, keeping comments and layout. It
prints one line per change (`onto: 0.1.0 -> 0.2.0`) or `Nothing to change.`

### `pin`

```sh
release.py pin --run RUN_ID [--package NAME] [--dry-run]
```

Points each [`ci-artifact`](configuration.md#ci-artifact) that has a `name`
at the matching artifact of CI run `RUN_ID`, and rewrites only its
`artifact:` and `sha256:` values in `rab.yml`, keeping comments and layout.
Run it after the release-candidate CI run you mean to ship has passed, so
nobody copies artifact ids or checksums by hand.

Before it writes anything, it checks the pin as the release run will:

- the run completed successfully;
- exactly one unexpired artifact of the run matches each `name` (a glob);
- the archive's SHA-256, computed from the downloaded bytes, is the digest
  GitHub records;
- `files` selects at least one member, every one a safe path whose name
  carries exactly the package's version.

It prints the run and one line per pin, for example:

```text
run 44279129426 (push on release/v0.0.3-rc, built from 99aeb3ebc127):
intentumdiff-python: artifact 1 (candidate-evidence-ubuntu-latest-*): 1 -> 14421310046 candidate-evidence-ubuntu-latest-1 sha256 cf35a90e7ddd (intentumdiff_python-0.0.3b1-py3-none-manylinux_2_39_x86_64.whl)
Wrote rab.yml. Commit it on its own (the pin is the only change rule 4 allows after the build), then tag.
```

It warns when tagging the commit you are on would be refused because that
commit changes more than `rab.yml` since the run's commit, or doesn't
descend from it. A `ci-artifact` without a `name` is left as it is, with a
warning. `--package` pins one package's artifacts; `--dry-run` checks and
prints without writing.

Before the first pin, write any placeholder (`artifact: 1`, a 64-zero
`sha256`) for `pin` to replace. It reads the token from `GH_TOKEN` or
`GITHUB_TOKEN`, else from the GitHub CLI (`gh auth token`). The token needs
`actions: read` on the repository.

### `status`

```sh
release.py status [--offline]
```

First, one line about the installed copy: its version, rab's latest release
(from GitHub's REST API, no token needed), whether the copy is behind it, and
which of the copy's files differ from that release's. `--offline` (or
`RAB_OFFLINE=1`) skips it, and when GitHub does not answer it says so and
carries on. See [Updating rab](getting-started.md#knowing-a-newer-rab-is-out).

```text
rab v2.3.0 installed; v2.4.0 is the latest release: install it again from a checkout of v2.4.0 (git -C ../release-asset-bundle checkout v2.4.0, then release.py install)
  files that differ from v2.4.0:
    .github/rab/publish-pypi/requirements.txt
```

Then it prints the release, its tag and where the tag is on the remote, then one line
per package: the package, its record tag, the commit that tag is on (or
`untagged`), and `published` or `due`. Under a `github` package with
`homebrew` or `chocolatey`, one line per such channel gives its
[retry policy](recovery.md#what-each-channel-allows-again-the-retry-policy)
and its state, read live once the release is out: `merged`, `proposed`,
`prerelease` or `due` for Homebrew; `listed`, `submitted`, `due`, or
`rejected: publish a new version` (terminal: not retried) for Chocolatey.

```text
Release 0.2.0 (tag release-0.2.0: not tagged)
  onto 0.2.0 (crates.io)                           onto-v0.2.0                  untagged             due
  onto-cli 0.2.0 (crates.io)                       onto-cli-v0.2.0              untagged             due
```

It asks each registry over HTTPS, so it needs network access.

### `tag`

```sh
release.py tag [--commit SHA] [--release X.Y.Z] [--remote NAME] [--timeout SECONDS] [--dry-run]
```

Tags the release and waits for its run to publish it.

| Option | Default | Meaning |
|---|---|---|
| `--commit SHA` | | Release this commit. |
| `--release X.Y.Z` | | Release (or finish) this release name. |
| `--remote NAME` | `origin` | The remote to read tags from and push them to. |
| `--timeout SECONDS` | `10800` (3 hours) | How long to wait for the run. Run `tag` again to keep waiting. |
| `--dry-run` | off | Print what would be tagged, moved or waited for; push nothing and wait for nothing. |

**Which commit.** In order:

1. `--commit`, if given. A release tagged on an earlier commit whose run has
   ended is carried here when this commit ships the same files
   (`carry` below). Without `--commit`, when the commit chosen below fails
   `check` and `HEAD` (on the default branch, the same release) passes it,
   `HEAD` is used the same way, with a `note`.
2. Otherwise, a release that is already tagged and not finished: the one named
   by `--release`, or else the newest tagged release (by version) if it
   still has a due package, or a published `github` package whose Homebrew
   or Chocolatey channel is not done (only while `HEAD` names that release;
   otherwise it prints a `note`). `tag` goes back to that commit. A tag whose run
   provably published nothing does not hold its commit.
3. Otherwise, with `--release`, the last commit on `<remote>/<branch>`
   (first-parent history) whose `rab.yml` names that release.
4. Otherwise `HEAD`.

The commit must be on `<remote>/<branch>` **as last fetched** (`tag` does not
fetch the branch): run `git pull` or `git fetch` first.

**What it checks.** It refuses when a package tag on the remote is not that
package's own record ([collisions](configuration.md#record-tags-and-collisions)),
when `rab.yml` at the commit fails `check`, and when the release would
be split (rule 4).

**What it does**, one line per package:

| Line | Meaning |
|---|---|
| `skip   <tag>` | the package is already published, and so is every channel made from it |
| `finish <tag>` | the package is published, but a channel made from it (`homebrew`, `chocolatey`) is not done; it is due again, alone |
| `keep   <tag>` | the record tag is already on this commit |
| `tag    <tag>` | a new record tag on this commit |
| `move   <tag>` | the record tag is on another commit whose run published nothing; it is moved here |
| `carry  <tag>` | with `--commit`: the record tag is on an earlier commit that ships the same files, and its run there ended without publishing this package; it is moved here ([recovery](recovery.md#case-2-the-run-published-part-of-the-release)) |
| `wait   <tag>` | the record tag is on another commit that ships the same files, and that commit's run may still publish it; `tag` waits for that run |

Then the release tag:

| Line | Meaning |
|---|---|
| `tag    release-X` | a new release tag, which starts the run |
| `move   release-X` | it was on another commit whose run ended before publishing; it is moved here |
| `carry  release-X` | with `--commit`: it was on an earlier commit whose run ended without success after publishing part of the release; it is moved here, with a `Carried-from:` trailer |
| `retag  release-X` | it is on this commit but its run failed (or succeeded with only channels left to finish); it is pushed again, starting a new run that publishes only what is still due |
| `wait   release-X` | it is on this commit and its run is live (or succeeded); `tag` only waits |

Tags are annotated. A record tag's message is:

```text
onto-cli 0.2.0 (crates.io)

Release: 0.2.0
Commit: 9f1c2e7d4b5a6c3e8f0a1b2c3d4e5f6a7b8c9d0e
```

The release tag's message starts `Release 0.2.0`, lists the packages it
publishes, and ends with the same `Release:` and `Commit:` lines.

`tag` deletes moved tags in one atomic push, pushes all record tags in a second
atomic push, then pushes the release tag on its own (GitHub starts no workflow
for a push of more than three tags).

**Waiting.** `tag` then polls every 30 seconds until the run has succeeded and
every due package is on its registry. Then it polls the due `homebrew` and
`chocolatey` channels up to ten more times, and names any not done in a
`note` instead of waiting longer. If the run fails, it stops and says how
many packages were published. If `--timeout` passes while the run is still
going, it says so and names the run; run `tag` again to keep waiting. Running
`tag` while a run is live changes nothing: it prints `wait` and waits.

`tag` follows runs with the GitHub CLI (`gh run list`, `gh api`). Without `gh`
it cannot see runs, so it never proves that a run published nothing: it does
not move or retag tags, and it waits on the registries alone. See
[Recovering a failed release](recovery.md).

### `install`

```sh
python3 ../release-asset-bundle/scripts/release.py install [--into DIR]
```

Run from a checkout's script (a clone of
`buchochelliq-labs/release-asset-bundle`), in the repository to install into
(or name it with `--into`). It refuses to run from an installed copy, and to
install into the kit itself. It replaces `.github/rab/`, writes
`.github/workflows/rab-build.yml`, writes a starter
`.github/workflows/release.yml` only if there is none (and, when `rab.yml`
declares `indexes:`, a starter `.github/workflows/sign-index.yml` if there is
none), and prints every path written. The version recorded is `git describe --tags --match 'v[0-9]*' --always --dirty` of
the checkout. See [Getting started](getting-started.md#1-install-the-copy).

It also keeps Dependabot off the copy: it adds `exclude-paths` for
`.github/rab/**` (and `.github/workflows/rab-build.yml` for
`github-actions`) to the `github-actions`, `pip` and `npm` entries of
`.github/dependabot.yml`, editing only the lines it adds, or writes a minimal
file when there is none and the repository has workflows, Python manifests or
a `package.json` at its root. It prints what it changed, and what it could not (an entry in
flow style, a directory inside the copy). See
[Updating rab](getting-started.md#dependabot-stays-off-the-copy).

In a repository with release-kit 1.x's layout, `install` first migrates it,
and prints each change:

- `release-kit.yml` becomes `rab.yml` (with `git mv` when git tracks it);
- `.github/release-kit/` and `.github/workflows/release-kit-build.yml` are
  removed (the new copy is written at `.github/rab/` and
  `.github/workflows/rab-build.yml`);
- in every workflow under `.github/workflows/` (your `release.yml`, and a CI
  workflow that runs `check` or `vendored`), `.github/release-kit/` becomes
  `.github/rab/` and `release-kit-build.yml` becomes `rab-build.yml`.

It refuses, changing nothing, when both `rab.yml` and `release-kit.yml`
exist. See [Migrating from release-kit 1.x](migrating-to-rab.md).

### `vendored`

```sh
release.py vendored
```

Checks the installed copy against `.github/rab/manifest.json`. It
fails if the manifest is missing, if a listed file is missing or edited, or if
a file not in the manifest was added under `.github/rab/`
(`__pycache__` is ignored). On success it prints
`rab v2.0.0: the installed copy is unmodified.` Run it in CI.

A copy still at release-kit 1.x's `.github/release-kit/` (with no
`.github/rab/`) is checked there, with a warning to install again. A
`.github/release-kit/` left next to `.github/rab/` is a problem.

### `estate`

```sh
release.py estate check|repositories|plan [--manifest FILE]
release.py estate pin NAME --run RUN_ID [--dry-run] [--manifest FILE]
release.py estate release --orchestrator-run URL [--package NAME] [--dry-run] [--manifest FILE]
release.py estate step [--workflow FILE]
```

Releases packages of several repositories, in order, from a JSON manifest
(`release.json`): pins each one's release-branch CI artifacts, tags it with
an annotated tag ending `Release-Orchestrator: URL`, dispatches its own
`publish.yml` with every pin as an input, and checks its registry. `step`
prints, or writes into a package's workflow, the release-mode step those
workflows embed. See [Estate releases](estate.md).

### `index`

```sh
release.py index check|status|verify [--live]|sign|due [--force]|alert|deploy [--name NAME]
release.py index rotate --main-pub PUB [--backup-pub PUB] [--revoke-main] [--name NAME]
release.py index cancel-stale [--run-id ID]
```

Signed indexes, from `rab.yml`'s `indexes:`: `check` verifies the key chain
and the committed index; `sign` builds it, gives it the next serial and a new
expiry, signs it with the key in `RAB_MINISIGN_KEY` (password in
`RAB_MINISIGN_PASSWORD`) and verifies it; `status`, `verify` and `due` report
on it; `rotate` writes the next key generation and how to sign it; `alert`
keeps the expiry issue for the live index; `cancel-stale` cancels the signing
workflow's older runs that wait for approval; `deploy` deploys the sites it
names. See [Signed indexes](indexes.md#commands).

### `site`

```sh
release.py site plan [--site S] [--target T]
release.py site build --site S
release.py site render --site S --target T --dir DIR
release.py site deploy --site S --target T [--dir DIR] [--url URL] [--no-verify]
release.py site verify --site S --target T [--dir DIR] [--url URL]
```

Deploys the static sites in `rab.yml`'s `sites:`: `plan` prints what each
target gets (JSON, the rendered host files included), `render` writes the
host's files into a built directory, `deploy` builds, renders, deploys and
verifies, and `verify` fetches files back and compares their SHA-256. The
`deploy-site` action runs them in CI. See [Sites](sites.md).

## CI commands

These take the gate's *selection*: a JSON list with one object per selected
package, in `rab.yml` order:

```json
[{"name": "onto", "registry": "crates.io", "version": "0.2.0",
  "manifest": "crates/onto/Cargo.toml", "tag": "onto-v0.2.0", "slug": "onto",
  "channels": ["crates.io"]}]
```

`channels` lists what is due for the package: its registry, then for a
`github` package the `homebrew` and `chocolatey` channels it has. A published
`github` package selected only to finish a channel lists just that channel:
`plan`, `preflight`, `verify` and `consume` leave it out of its registry, and
`publish-github` skips it. A selection without `channels` (from an older
gate) means every channel.

Commands that write outputs append `key=value` lines to the file named by
`GITHUB_OUTPUT`.

### `gate`

```sh
release.py gate TAG [--remote NAME] [--verify-only]
```

| Option | Default | Meaning |
|---|---|---|
| `TAG` | | the release tag, which must be checked out with full history |
| `--remote NAME` | `origin` | |
| `--verify-only` | off | select the release's published packages, to verify them again |

It refuses unless:

1. `TAG` is an annotated tag;
2. `rab.yml` at the tagged commit passes `check`;
3. `TAG` is that commit's release tag;
4. the commit is on `<remote>/<branch>` (fetched first);
5. the tag's message records `Release: <name>` and `Commit: <sha>`;
6. no unpublished package's tag on the remote belongs to something else;
7. the release is not split;
8. at least one package is due, or a channel made from a published
   `github` package whose record tag is on the commit (see
   [the retry policy](recovery.md#what-each-channel-allows-again-the-retry-policy));
9. every due package's record tag is on the commit, and annotated.

It prints `selected`, `selected for <channel> (<state>)` or `not selected`
for each package.

With `--verify-only`, steps 7–9 are replaced: it selects every package whose
record tag is on the commit, and refuses if none is, or if any of them is not
yet published (`Run release.py tag again to publish them`).

Outputs:

| Output | Value |
|---|---|
| `sha` | the tagged commit |
| `release` | the release's name |
| `selection` | the selection (JSON) |
| `verify-only` | `true` or `false` |
| `github`, `crates-io`, `pypi`, `npm`, `vscode` | `true` when the selection has a package of that registry due on it (not one selected only for its channels) |
| `homebrew`, `chocolatey` | `true` when a selected package has that channel due |

### `plan`

```sh
release.py plan --selection JSON
```

The build matrix: one job per artifact of each selected package, and per
target for `rust-binary` and `maturin`. It prints `build  <id> on <runner>`
per job and writes two outputs: `jobs` (a JSON list for a matrix's `include`)
and `count`.

Each job carries `id`, `kind`, `os`, `target`, `package`, `slug`, `version`,
`registry`, `manifest`, `tag` (the package's record tag, which the build
job checks out) and `test`, plus what its kind needs (`bin`, `crate`,
`include`; `cargo`; `dir`; `run`, `outputs`). Job ids:

| Kind | Job id |
|---|---|
| `rust-binary` | `<slug>-rust-binary-<target>` |
| `maturin` | `<slug>-maturin-<target>`, plus `<slug>-sdist` |
| `python`, `vsix`, `command` | `<slug>-<kind>` for a package's first artifact; `<slug>-<kind>-<n>` for the artifact at 0-based position `n` after that |

Two artifacts that plan the same job id are refused.

### `build`

```sh
release.py build --job JSON [--out DIR]
```

Builds one planned job into `--out` (default `dist`), as described per kind
in the [reference](configuration.md#artifacts). Then it runs the artifact's
`test`, if any, and for a `github` package writes a `.sha256` beside every
file. It fails if the job produced no files. For `maturin` jobs the build
action has already run maturin; this step adds the test and checksums.

### `preflight`

```sh
release.py preflight --registry REGISTRY --selection JSON
```

Just before uploading: refuses if any selected package of `REGISTRY` is
already published (`already on crates.io: ...; a published version is
permanent`). Another run may have published it since the gate.

For `crates.io` it first runs `check`'s
[crates.io checks](registries/publishing-to-crates-io.md) on the selected
crates, and refuses (`not ready for crates.io: ...`) before writing any
output. Then it asks crates.io which selected crates do not exist yet,
and writes three outputs:

| Output | Value |
|---|---|
| `new_crates` | JSON list of the selected crates with no version on crates.io |
| `new_crate` | `true` if that list is not empty |
| `existing_crate` | `true` if at least one selected crate already exists |

For `vscode` it asks each registry separately and writes `uploads`: a JSON
list of `{name, version, marketplace, open-vsx}`, `true` where that registry
still lacks the version. A package with `open-vsx: true` that the Marketplace
already lists is not refused while Open VSX lacks it: only the missing upload
is made. With an Open VSX upload due and no `OVSX_PAT` in the environment, it
refuses before anything is uploaded.

### `publish-crates`

```sh
RELEASE_TRUSTED_TOKEN=... RELEASE_NEW_CRATE_TOKEN=... \
  release.py publish-crates --selection JSON [--new-crates JSON]
```

| Option | Default | Meaning |
|---|---|---|
| `--selection` | | the gate's selection |
| `--new-crates` | `[]` | `preflight`'s `new_crates` output |

Tokens come from the environment, never the command line:
`RELEASE_TRUSTED_TOKEN` (the Trusted Publishing token) and
`RELEASE_NEW_CRATE_TOKEN` (the token for first versions).

It splits the selected crates, in order, into runs that share a credential:
existing crates use the trusted token, new crates the new-crate token. If a
run's token is missing it refuses before uploading anything. Then it runs one
`cargo publish --dry-run --locked -p A -p B ...` for all of them, and one
`cargo publish --locked -p ...` per run. For example, with `onto` new and
`onto-cli` existing, it publishes `onto` with the new-crate token, then
`onto-cli` with the trusted one. Publishing several crates in one `cargo
publish` needs Cargo 1.90 or later.

### `pypi-upload`

```sh
release.py pypi-upload --dir DIR [--attestations true|false]
```

Uploads every `.whl` and `.tar.gz` in `--dir` to PyPI with Trusted
Publishing; the [publish-pypi action](registries/pypi.md#publish) runs it
with the Python of a virtualenv holding twine and pypi-attestations. In
order:

1. `twine check` on every file;
2. a short-lived API token: `GET https://pypi.org/_/oidc/audience`, GitHub's
   OIDC token for that audience (`ACTIONS_ID_TOKEN_REQUEST_URL`, which needs
   `id-token: write`), and `POST https://pypi.org/_/oidc/mint-token`. The
   token is masked (`::add-mask::`) before anything else runs. When PyPI
   refuses the exchange, the error shows PyPI's reasons and the token's
   claims (repository, workflow, environment) to compare with the trusted
   publisher;
3. with `--attestations true` (the default), `pypi-attestations sign`, which
   writes a PEP 740 attestation beside each file, signed with the job's
   identity through Sigstore;
4. each file's sha256, md5 and blake2_256;
5. `twine upload --verbose --attestations` with the token.

There is no `--skip-existing`: `preflight` has already refused a version
PyPI has.

### `verify`

```sh
release.py verify --registry REGISTRY --selection JSON [--timeout SECONDS]
```

Waits until every selected package of `REGISTRY` is served, checking every 20
seconds, for up to `--timeout` seconds (default `900`). Prints
`on <registry>: ...`, or fails with `not on <registry> after N minutes`.

What "served" means per registry:

| Registry | Check |
|---|---|
| `github` | the release on the package's tag exists and has at least one asset |
| `crates.io` | `crates.io/api/v1/crates/<name>/<version>` answers 200 |
| `pypi` | `pypi.org/pypi/<name>/<version>/json` answers 200 |
| `npm` | `registry.npmjs.org/<name>/<version>` answers 200 |
| `vscode` | the Marketplace's extension query lists the version; with `open-vsx: true`, also `open-vsx.org/api/<publisher>/<name>/<version>` answers 200 |

### `record`

```sh
release.py record --tag TAG [--sha SHA] [--selection JSON] [--verify-only true|false]
                  [--needs JSON] [--dist DIR] [--out FILE]
release.py record --schema
```

| Option | Default | Meaning |
|---|---|---|
| `--tag` | | the release tag the run was for |
| `--sha` | the tag's commit | the gate's `sha` output (empty when the gate failed) |
| `--selection` | none | the gate's `selection` output |
| `--verify-only` | `false` | the gate's `verify-only` output |
| `--needs` | `{}` | the job's `toJSON(needs)`: each job's `result` |
| `--dist` | `dist` | where the `release--*` build artifacts were downloaded |
| `--out` | `release-record.json` | the file to write |
| `--schema` | | print the record's JSON Schema and stop |

Writes the run's [release record](release-record.md): every package of
`rab.yml` at the commit, whether the gate selected it, its publish
job's result, its outcome, its registry URL and the SHA-256 of the files built
for it. A selected package whose publish job did not succeed is looked up on
its registry, as `verify` does. It checks the record against its schema,
prints one line per package (also to the job summary), and refuses if a
selected package's publish job is not in `--needs`, or a built file does not
match its `.sha256`.

### `consume`

```sh
release.py consume --registry REGISTRY --selection JSON
```

Uses each selected package as a stranger would: in a fresh temporary
directory, with `CARGO_REGISTRY_TOKEN`, `NODE_AUTH_TOKEN` and
`PYPI_API_TOKEN` emptied.

| Registry | What it does |
|---|---|
| `crates.io`, a crate with a binary | `cargo install <name> --version =<version> --locked` into a temporary root |
| `crates.io`, a library | `cargo new --lib consumer`, `cargo add <name>@=<version>`, `cargo check` |
| `pypi` | a new virtualenv, then `pip install --no-cache-dir <name>==<version>` |
| `npm` | `npm view <name>@<version> version` |
| `github`, `vscode` | nothing (`verify` has already seen the files) |

A crate "has a binary" when its `Cargo.toml` has a `[[bin]]` table or there
is a `src/main.rs` beside it. A registry's index can lag behind its API, so
the install, add or view step is tried up to 10 times, 30 seconds apart.
Prints `used   <package> as a consumer would` per package.
