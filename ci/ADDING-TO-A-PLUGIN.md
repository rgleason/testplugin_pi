# Adding the CI release automation and catalogue PR to another plugin

These steps copy testplugin_pi's release pipeline into another plugin. After them, a push to master builds every platform, waits for your approval, uploads to Cloudsmith prod and opens a PR on OpenCPN/plugins. Full details: `ci/RELEASE-PIPELINE.md` and `ci/PUBLISHING.md` in testplugin_pi.

## 1. Copy the files from testplugin_pi

Copy these unchanged:

```
ci/catalogue-pull-request.py        ci/check-publication-config.py
ci/check-publication-request.py     ci/deploy-reviewed-artifacts.py
ci/embed-package-metadata.py        ci/prepare-alpha-artifacts.py
ci/prepare-publication-artifacts.py ci/stage-reviewed-artifacts.sh
ci/validate-catalogue-packages.py   ci/publish_stage.py
ci/publish_upload.py                ci/fetch-xml.sh
ci/ocpn-plugins.xsd                 ci/ocpn-plugin.xsd
ci/catalogue/ocpn-plugin.xsd        ci/tests/
ci/RELEASE-PIPELINE.md              ci/PUBLISHING.md
ci/ADDING-TO-A-PLUGIN.md            cmake/in-files/cloudsmith-upload.sh.in
.circleci/config.yml
```

If the plugin's `cmake/` folder comes from an older template, update it from testplugin_pi first.

## 2. Edit the plugin's own settings

| File | What to change |
| --- | --- |
| `.circleci/config.yml` | Keep only the build jobs this plugin builds, in all four workflows (`build_all`, `release`, `tagged`, `selected`). Debian and Flatpak are matrices: change the `release` list (e.g. `[bookworm, trixie, forky]`) or the `sdk` list (e.g. `["24.08", "25.08", "26.08"]`). Set the `catalogue_fork` default to `<your-github-user>/plugins`. Leave the `only` default empty. |
| `ci/publication.json` | `package`, `name` (the XML `<name>`), `repository` (Cloudsmith prod, e.g. `opencpn/<plugin>-prod`), `source` (the plugin's GitHub URL) and one `targets` entry per build job, e.g. `build-debian-x86_64-trixie`. |
| `ci/publish-targets.txt` | The same build job names, one per line. |
| `CMakeLists.txt` | `CLOUDSMITH_USER` and `CLOUDSMITH_BASE_REPOSITORY` (the repository name without `-prod`). |

## 3. Check locally

```
python -m unittest discover -s ci/tests
python ci/check-publication-config.py
```

Both must pass. The second one checks that `config.yml`, `ci/publication.json` and `ci/publish-targets.txt` list the same build jobs in every workflow, and names any job that is missing.

## 4. Set up CircleCI

1. Make sure the plugin's alpha, beta and prod repositories exist on Cloudsmith.
2. Add `CLOUDSMITH_API_KEY` as a project environment variable.
3. In **Project Settings → Advanced**, leave **Pass secrets to builds from forked pull requests** off.
4. In **Organization Settings → Contexts → `opencpn-plugins-pr`**, add this project to the project restriction. Plugins in the same CircleCI organization share this context and its `CATALOGUE_GITHUB_TOKEN`, so you set them up only once. A plugin in another organization needs its own context and token.

## 5. Test, then release

1. Trigger a pipeline on a branch with the parameter `only` set, e.g. `trixie msvc`. Only the matching builds run, nothing is uploaded, and each job's tarball and XML are on its **Artifacts** tab.
2. Push to a branch other than master. All builds run and the alpha build is uploaded to `<plugin>-alpha`.
3. Raise the version in `CMakeLists.txt`, commit and push to master.
4. In CircleCI, check the artifacts at `hold-for-publication-approval`, then approve. The upload and the OpenCPN/plugins PR follow.

If the PR job fails, the release is already on Cloudsmith prod. Use **Rerun → Rerun from failed** after fixing the setup, or make the PR manually with `ci/fetch-xml.sh` (see `ci/RELEASE-PIPELINE.md`).
