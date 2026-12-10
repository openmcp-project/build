# Versioned build releases

A build version is a Git tag such as `v1.0.0` or `v1.1.0-rc.1`. It covers the
shared workflows, actions, Taskfiles and scripts. Downstream binary release
behavior is unchanged.

Remote workflow/action references remain pinned to the tag's full **commit** SHA
(not an annotated tag's object SHA), with the version in the comment:

```yaml
uses: openmcp-project/build/.github/workflows/ci.lib.yaml@<full-commit-sha> # v1.0.0
```

## GitHub release workflow

1. **Choose a reviewed commit on `main` and an unused version.** Use a stable
   version such as `v1.0.0` or a prerelease such as `v1.1.0-rc.1`. The commit's
   checks should be green, and it must include this release workflow.

2. **Create and push the tag.** From a clone of the build repository:

   ```sh
   git fetch origin main --tags
   VERSION=v1.0.0
   SHA=$(git rev-parse origin/main)
   # Verify SHA is the reviewed commit you want to release.
   git tag -a "$VERSION" "$SHA" -m "Build $VERSION"
   git push origin "refs/tags/$VERSION"
   ```

   Follow the repository's tag protection and signing policy; never move an
   existing release tag. Tags become visible to Renovate immediately, even
   before the release is published.

3. **Check the automatically started workflow.** Open **Actions → Build Draft
   Release** and wait for **Validate tag and create draft** to succeed. The tag
   push starts the workflow; there is no manual version input. It validates the
   version and that the tagged commit belongs to `main`, then creates a draft
   with generated notes. Prerelease tags produce drafts marked as prereleases.
   Invalid versions, off-main commits and existing releases cause the run to fail.

4. **Review and publish the draft.** Open **GitHub → Releases**, edit the draft
   for your version, review its tag and notes, and click **Publish release**.
   Publication is not automatic.

The workflow uses `GITHUB_TOKEN` with `contents: write`; no App private key is
required. It does not create or move tags, or enforce tag protection, approval,
commit checks or signature verification. Moving aliases such as `v1` are not
release versions. Deleted tags do not create releases.

## Consumer references and Renovate

`hack/common` and all remote build references use the same release commit. Local
actions under `./hack/common` follow the submodule's gitlink. Renovate tracks the
submodule's version through `.gitmodules`:

```ini
[submodule "hack/common"]
    path = hack/common
    url = https://github.com/openmcp-project/build.git
    branch = v1.0.0
```

The existing `github>openmcp-project/.github:renovate-config` preset already
pins workflow SHAs, enables submodule updates and groups build updates together.
No additional preset is needed. Exact version comments on workflow pins and the
tag in `.gitmodules` let Renovate track release versions instead of `main`.
Review that the gitlink, workflow SHAs and version comments agree before merging.

**Git limitation:** a tag in the `branch` field is supported by Renovate, but not
by `git submodule update --remote`. Normal pinned checkouts use
`git submodule update --init --recursive`.
