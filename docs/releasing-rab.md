# Releasing rab

rab releases itself with rab, the way every repository that uses it does:
`rab.yml` declares a package, `release.py tag` pushes its tags, and
`.github/workflows/release.yml` checks, builds and publishes it. The one
difference is which rab does the releasing.

## The previous release releases the next

`.github/rab/` in rab's own repository is an **installed copy of rab's
previous release**, put there by that release's `release.py install`, exactly
as in any other repository. Its `manifest.json` says which version it is, and
`release.py vendored` (in CI) checks it is unmodified. The working tree's
`scripts/`, actions and workflows are the **next** version: they are what gets
built and published, never what publishes.

So a release is never run by the code it releases. A bug in the new version
cannot break or fake its own release, and every release of rab goes through
the same path, gate and checks as a release of any repository using it.

| What | Where |
|---|---|
| The version | `VERSION` in `scripts/release.py`, and `pyproject.toml`'s `version` (the package's manifest; a test keeps them equal) |
| The package | `rab` in `rab.yml`: registry `github` |
| The GitHub release | on the record tag, `vX.Y.Z`, titled `rab X.Y.Z`, as every rab release has been |
| The tag that starts the run | the release tag, `release-X.Y.Z` |
| The notes | `scripts/changelog_section.py`: the version's `### vX.Y.Z` section of [the changelog](changelog.md) (the run fails if there is none) |
| The assets | `rab-X.Y.Z.tar.gz` (`git archive` of the tagged commit, without `.github/`), its `.sha256`, `SHA256SUMS`, and build provenance attestations |
| The workflow | `.github/workflows/release.yml`: the template trimmed to `gate`, `ci`, `build`, `publish-github` and `record`, using `./.github/rab/` |

### Why these tags

The GitHub release goes on a package's **record** tag, and `release.py
status` in every repository reads rab's latest GitHub release and expects
`vX.Y.Z`. So the record tag is `v{version}`, keeping the `vX.Y.Z` history, and
the release tag, which must differ from it, is the default `release-{release}`.
The workflow triggers on `release-*` only, so a `vX.Y.Z` tag never starts a
run by itself.

### What the tarball ships

Everything tracked outside `.github/` (`.gitattributes` keeps rab's own CI,
release workflow and installed copy out of `git archive`). The package's
`paths` in `rab.yml` list exactly that, and a test fails if a tracked file
outside `.github/` matches none of them. So a change to `.github/` alone (a
fix to `release.yml`, a reinstall) does not count as a different `rab X.Y.Z`
([rule 4](configuration.md#paths-what-a-package-ships)), and a stopped release
can be finished from a later commit that only fixes the workflow.

The tarball's own `test` in `rab.yml` unpacks it and checks that
`scripts/release.py --version` prints the version, and that the files
`install` reads from a checkout are there.

## To release vX.Y.Z

1. **A pull request bumps the version.** Move the changelog's
   `### Unreleased` entries under `### vX.Y.Z` (the next patch, minor or major:
   [versions have no gaps](changelog.md#how-rab-is-versioned)), set
   `VERSION = "X.Y.Z"` in `scripts/release.py` and `version = "X.Y.Z"` in
   `pyproject.toml`, then copy it into `rab.yml` with the installed copy:

    ```sh
    python3 .github/rab/scripts/release.py sync
    python3 .github/rab/scripts/release.py check
    python3 -m unittest discover -s tests
    ```

    The tests fail while `VERSION`, `pyproject.toml`, `rab.yml` and the
    changelog's newest section disagree. Merge it.

2. **On `main`, tag it with the previous release's tagger.** From GitHub:
   **Actions → start release → Run workflow** on `main`, with `dry_run` on
   (the default), shows the plan and tags nothing. With `dry_run` off it plans
   again, then waits for a reviewer of the `release` environment to approve;
   it then tags that commit and waits for the run. If `main` or the tags moved
   so that the plan is no longer the approved one, it stops and tags nothing
   ([one-time setup](#the-start-release-button)).

    Or on your own machine, from an up-to-date checkout of `main` (with `gh`
    signed in, to follow the run):

    ```sh
    git switch main && git pull --ff-only
    python3 .github/rab/scripts/release.py tag --dry-run
    python3 .github/rab/scripts/release.py tag
    ```

    Either way, the dry run should plan exactly:

    ```text
    Release X.Y.Z from <sha> (the local checkout (HEAD))
    tag    vX.Y.Z at <sha> (a record)
    tag    release-X.Y.Z at <sha> (starts the release run: rab)
    Dry run: nothing was tagged.
    ```

    `tag` pushes `vX.Y.Z`, then `release-X.Y.Z`, and waits until the run has
    published the release. Only the maintainer pushes tags.

3. **The run publishes it.** `release-X.Y.Z` starts `release.yml`: the gate
   checks the tags and `rab.yml` on the tagged commit, CI runs once more on
   it, the build makes and tests the tarball, and `publish-github` creates
   the GitHub release on `vX.Y.Z` as a draft, uploads and attests the files,
   downloads them again to check every checksum, and publishes it. `record`
   uploads the run's [release record](release-record.md). If anything fails,
   fix the cause and run `tag` again ([Recovering a failed
   release](recovery.md)).

4. **A pull request installs the new release.** Once vX.Y.Z is out, install
   it into `.github/rab/` from a second checkout at the tag (`install` will
   not install a checkout into itself):

    ```sh
    git worktree add ../rab-vX.Y.Z vX.Y.Z
    python3 ../rab-vX.Y.Z/scripts/release.py install --into .
    python3 .github/rab/scripts/release.py vendored
    ```

    Commit `.github/` ("Install rab vX.Y.Z") and merge it. That release then
    releases the next one. [`templates/rab-update.yml`](https://github.com/buchochelliq-labs/release-asset-bundle/blob/main/templates/rab-update.yml),
    copied to `.github/workflows/`, opens this pull request by itself each
    week (it needs "Allow GitHub Actions to create and approve pull requests").
    Review what `install` changed in `release.yml`: nothing, since it is not
    rewritten once it exists; a template change worth taking is copied by hand.

### The start release button

`.github/workflows/start-release.yml` runs the installed copy's `release.py
tag`. It needs, once:

- **a GitHub App** owned by the organization and installed on this repository,
  with **Contents: read and write** and no webhook. A tag pushed with a
  workflow's own token starts no workflow, so the App pushes them. One App can
  serve every repository that has the button;
- **a `release` environment** limited to `main`, with a **required reviewer**
  (without one, `dry_run` off releases with no approval), holding the App's
  `RELEASE_APP_CLIENT_ID` and `RELEASE_APP_PRIVATE_KEY` as secrets.

The plan needs neither. Running the button again finishes a release that
stopped, as `tag` does.

The installed copy is never newer than `VERSION` (a test checks it): between
steps 3 and 4 it is the release before, after step 4 the same one.

## Releases made by hand (v2.4.4 and earlier)

v2.4.4 and earlier were tagged by hand (annotated `vX.Y.Z` tags whose message
is `rab vX.Y.Z`) and given GitHub releases by hand, with generated notes and
no uploaded assets. rab does not take them over. While `VERSION` is still
2.4.4, `tag --dry-run` refuses, which is right: it will not publish v2.4.4
again.

```text
error: these tags already exist for something else:
  v2.4.4 at 735319e8ddab: not rab 2.4.4 (github)'s record
Give the package a tag format of its own in rab.yml (for example `tag: "python-v{version}"` for a PyPI package named like a crate), or bump its version.
```

The first version rab releases itself is the next one.
