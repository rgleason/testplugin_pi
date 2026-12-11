# Staged publication: CircleCI → Cloudsmith → OpenCPN/plugins

The template's build jobs no longer upload on their own. Every platform builds
first; then one job checks the whole set together, and only then is anything
uploaded, all or nothing. A push to master is a release, as in weather_routing_pi:
it stops for your approval, uploads to the prod repository and then opens the
OpenCPN/plugins catalogue pull request.

The build OS list is unchanged: it is whatever `.circleci/config.yml` builds.

## The flow

```
push to any other branch (alpha)
  all build jobs → publication-stage → publication-upload            (no approval)

tag push (beta, unchanged)
  all build jobs → publication-stage → catalogue-precheck (skipped)
    → hold-for-release-approval (you approve) → publication-upload

push to master (prod release)
  all build jobs → publication-stage → catalogue-precheck
    → hold-for-release-approval (you approve)
    → publication-upload → catalogue-dry-run → catalogue-pr          (prod only)
```

| Job | Script | What it does |
|---|---|---|
| each build job, step `deploy-code` | `cloudsmith-upload.sh` (from `cmake/in-files/cloudsmith-upload.sh.in`) with `PUBLISH_STAGE_DIR` set | Prepares the XML and tarball exactly as before (repository, version, tarball URL, `metadata.xml` inside the tarball), then keeps them, with a `job.json`, for the next job. Uploads nothing. |
| `publication-stage` | `ci/publish_stage.py` | Refuses the whole set if a platform from `ci/publish-targets.txt` is missing or extra; if platforms disagree on plugin, version, repository or commit; if an XML is malformed, misses a field or fails the upstream schema (`ci/ocpn-plugins.xsd`); if a tarball URL is not the Cloudsmith URL for its repository, name, version and file; if the `metadata.xml` inside a tarball differs from the XML; or if two jobs publish the same catalogue target. Writes `staged/publication.json` with SHA-256 for every file. |
| `catalogue-precheck` | `ci/publish_catalogue.py prepare --precheck` | Releases only, before the upload. Builds the catalogue change against OpenCPN/plugins as it is now and runs upstream's PR checks. Tarball URLs aren't live yet, so those are warnings here. |
| `hold-for-release-approval` | | You check `staged/publication.json` and `catalogue-precheck/SUMMARY.txt`, then approve. |
| `publication-upload` | `ci/publish_upload.py` | Re-checks every SHA-256 and the API key. For prod, refuses if any package of this version is already in the repository (a released version is never replaced). Uploads every file and waits for Cloudsmith to process each one. If one fails, deletes every package this run uploaded (`rollback.json`); otherwise writes `published.json`. With `run_workflow_deploy=false` it only checks. |
| `catalogue-dry-run` | `ci/publish_catalogue.py prepare` | Prod only (skipped otherwise). Clones OpenCPN/plugins, makes branch `<package>-<version>`, removes this plugin's older XML for the same target, target-version and arch, adds the new ones. Refuses a downgrade, and refuses to replace the same version from another build. Runs upstream's checks: `xmllint` with `ocpn-plugins.xsd`, `tools/check-metadata-urls` (URLs must be live now) and `git diff --check`. Keeps `SUMMARY.txt`, `catalogue.diff`, `pull-request.md` and the XML as artifacts. |
| `catalogue-pr` | `ci/publish_catalogue.py push` | Prod only. Rebuilds the change and refuses unless it is byte-identical to the dry run. Refuses a token whose account can write to OpenCPN/plugins directly. Pushes the branch to the fork over HTTPS and opens the PR into OpenCPN/plugins with `CATALOGUE_GITHUB_TOKEN` (context `opencpn-plugins-pr`). An OpenCPN maintainer merges it. |

## Channels

| Push | Repository | Version | Approval | Catalogue PR |
|---|---|---|---|---|
| master | `<user>/<repo>-prod` | `CMakeLists.txt` version, e.g. `1.0.368.0` | yes | yes |
| any other branch, no tag | `<user>/<repo>-alpha` | `<version>+<pipeline>.<commit>` | no | no |
| any other branch, commit has a tag | `<user>/<repo>-beta` | the tag | no | no |
| tag push (workflow `tagged`) | `<user>/<repo>-beta` | the tag | yes | no |

Alpha and beta work as before. The only change is that prod now comes from a push to
master, not from a tag: a tag pipeline always goes to beta, even when the tagged
commit is on master, and a tag on a master commit does not change a master release's
version. Branches `devel` and `tmp` are not built.

Every push to master needs a new version in `CMakeLists.txt`: a released version is
never replaced. `catalogue-precheck` (before the approval) refuses a version already in
the catalogue, and `publication-upload` refuses one already in the prod repository. To push to master without releasing,
just don't approve the hold.

Changes from the old per-job uploads:

- Nothing is uploaded unless every platform built and the whole set passed. A
  failed platform used to leave a partial release on Cloudsmith.
- Alpha builds of one pipeline now share one version (`+<pipeline number>`);
  each job used to get its own (`+<job number>`).
- Prod is never overwritten: an existing version blocks the release. Alpha and beta
  still replace a file of the same name and version (`--republish`), as before; a
  rollback there removes the new file but cannot bring back the replaced one.
- Uploads wait until Cloudsmith has processed each file (`--no-wait-for-sync` is gone).
- The collaborator check is gone. Uploads need `CLOUDSMITH_API_KEY`, and CircleCI does
  not give secrets to builds of pull requests from forks: keep "Pass secrets to builds
  from forked pull requests" **off** in the project settings.

## One-time setup

**Schemas:** `ci/ocpn-plugins.xsd` and the `ci/ocpn-plugin.xsd` it includes are pinned copies from OpenCPN/plugins; keep both.

**Cloudsmith:** `CLOUDSMITH_API_KEY` as before (project environment variable or
context). It must be able to write to the plugin's alpha, beta and prod repositories.

**GitHub and CircleCI, for the catalogue PR: the same as weather_routing_pi.**
- Fork of OpenCPN/plugins: `rgleason/plugins` (pipeline parameter `catalogue_fork`).
- A **classic** token with only the `public_repo` scope, from the fork's owner (a
  fine-grained token cannot open a PR into a repository you don't own). The account
  must not have write access to OpenCPN/plugins: the script refuses such a token.
- CircleCI context **`opencpn-plugins-pr`**, shared with weather_routing_pi, with the
  token as `CATALOGUE_GITHUB_TOKEN`. Its project restriction must include this
  project. Its expression restriction `pipeline.git.branch == "master"` fits, because
  releases run on master. Only `catalogue-pr` uses this context.

## Releasing

1. Set the new version and date in `CMakeLists.txt`, commit, and push to master.
2. In CircleCI, open the `release` workflow. Before approving, check
   `publication-stage` → Artifacts → `staged/publication.json` (channel `prod`, the
   right version and commit) and `catalogue-precheck/SUMMARY.txt` (files removed
   and added; the only expected warning is that the tarball URLs aren't live yet).
3. Approve `hold-for-release-approval`. The upload to prod, the dry run and the PR
   follow. Read `catalogue-dry-run/SUMMARY.txt`; the PR link is in the `catalogue-pr` log.

To build and check without uploading anything, trigger a pipeline with
`run_workflow_deploy=false`.

## Other plugins

`tp-copy.sh` copies `.circleci/*`, `ci/*` and `cmake/*`, which is everything this
needs. If a plugin builds a different set of jobs, edit its `ci/publish-targets.txt`
to list exactly its build jobs. The pipeline refuses a missing or extra job.

## Running the checks locally

```
python3 ci/publish_stage.py <dir with one folder per build job> staged
python3 ci/publish_upload.py staged --dry-run          # no upload
python3 ci/publish_catalogue.py prepare staged out --precheck
```
`prepare` accepts `--upstream <path or URL>` to test against a local clone of OpenCPN/plugins.
