# Workflow security

The shared workflows use explicit GitHub token permissions. GitHub App tokens
are separate from `GITHUB_TOKEN`; their permissions must be set separately.

## Tokens and checkout

| Workflow | App token | `GITHUB_TOKEN` |
| --- | --- | --- |
| `publish.lib.yaml` | `contents: read` for checkout | Job-level `packages: write` and `id-token: write` for publishing and signing |
| `release.lib.yaml` | `contents: write` for tags, releases and signed commits | Job-level `contents: read` and `pull-requests: read` for tools and changelog generation |
| `renovate-generate.lib.yaml` | `contents: write` for the signed generated commit | `contents: read` for tools |

Checkout does not persist credentials. Release tag pushes use a temporary Git
credential helper passed to that command only. It reads the app token from the
step environment and does not store it in `.git/config`. The signed commit
script uses the GitHub API, so it does not need checkout credentials either.

The `app_private_key` secret is preferred. The legacy
`OPENCONTROLPLANE_CI_PEM_FILE` name remains supported and is explicitly declared.
Callers should pass only the required secret instead of `secrets: inherit`.
This repository cannot change secret inheritance in other repositories.

## Go cache: trust boundaries, not a blanket ban

The release workflow keeps Go caching enabled by default. Caching is not, by
itself, evidence of a cache poisoning vulnerability.

A normal `pull_request` run writes caches under its PR merge ref. A release on
`main` cannot restore those PR merge-ref caches. It can restore caches visible
to `main`, so **all workflows that can write caches in that scope must run
trusted code**. In particular, do not check out or execute untrusted PR code in
privileged `pull_request_target` or `workflow_run` jobs that can write a cache
visible to the release. Do not use a shared writable remote build cache across
these trust boundaries either.

The release job now runs only for `push` events on `refs/heads/main`. This also
keeps its app credentials out of PR and arbitrary-ref calls. This matches the
33 release workflow callers found in GitHub code search during this review.
Those callers all used main pushes; one also filtered on the `VERSION` path.
The new guard deliberately skips other events and branches.

The review found no `pull_request_target` or `workflow_run` workflows in the
organization's indexed code search. The active organization default-branch
ruleset inspected through the Flux repository requires PR review, code-owner
review and CI checks. It also has app bypasses. These observations are a
snapshot, not a proof that every future caller or cache writer is safe.
Repository owners must protect `main`, review cache-writing workflows and treat
bypassing apps as trusted publishers.

If a caller cannot meet this condition, disable the Go cache for its release:

```yaml
jobs:
  release:
    uses: openmcp-project/build/.github/workflows/release.lib.yaml@<commit>
    with:
      go-cache: false
    permissions:
      contents: read # Download tools and read commits.
      pull-requests: read # Read merged PRs for the changelog.
    secrets:
      app_private_key: ${{ secrets.OPENCONTROLPLANE_CI_PEM_FILE }}
```

The release `setup-go` step has a narrow `cache-poisoning` ignore comment with
this rationale. It is a documented risk acceptance, not a technical guarantee.
In zizmor 1.33.1, replacing the release action with a `gh` script also removes the
publication sink recognized by this audit. A clean scan is therefore not proof
that the Go cache is safe; the trust-boundary requirements still apply.
Keep Go caches in ordinary CI/lint jobs unless their own trust boundaries require
otherwise. The publish composite action must also only be used with trusted
source and cache writers; the release guard does not protect other workflows.

## Other changes

- Shell scripts read versions as quoted environment variables instead of
  inserting GitHub expressions into shell source.
- Release creation uses the runner's `gh` CLI instead of a third-party release
  action. New releases use the changelog and generated release notes. Existing
  releases can be updated, and CLI assets are uploaded with `--clobber`.
- Action SHA pins are unchanged. Their version comments name the exact tag for
  that SHA rather than a moving major tag.
- Read-only jobs have explicit permissions and names. Jobs that only inspect
  the event payload or use an explicit Homebrew PAT get no `GITHUB_TOKEN`
  permissions.
- The local REUSE workflow keeps `./.github/workflows/...` with a narrow
  `self-repository` ignore. This established syntax works with the current
  actionlint validator; its suggested `$/...` replacement is not accepted by
  actionlint 1.7.12. This is an informational compatibility exception.

Neither exception is a repository-wide suppression. Recheck both when the
workflow model or tooling changes.

## Validation

The organization already runs zizmor on PRs and merge groups. To also include
informational findings locally, use zizmor 1.33.1 with online audits:

```sh
GH_TOKEN="$(gh auth token)" zizmor --persona pedantic --strict-collection .github
```

Do not commit or print the token. `--no-ignores` can be used to inspect the narrow
exceptions rather than hiding them.

The workflow regression tests use PyYAML 6.0.3:

```sh
python3 -m venv /tmp/build-workflow-tests
/tmp/build-workflow-tests/bin/pip install PyYAML==6.0.3
/tmp/build-workflow-tests/bin/python -m unittest discover -s tests -p 'test_workflow_security.py' -v
```

They check permission scopes, checkout settings, the main-only release guard,
shell handling of hostile version values, temporary Git authentication, tag
pushes and release CLI arguments. Git and GitHub CLI operations are tested
against local repositories or mocks. They do not publish a real release.
