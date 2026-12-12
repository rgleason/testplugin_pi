#!/usr/bin/env python3
"""Check release graph invariants after parsing YAML aliases.

From weather_routing_pi's ci/check-publication-config.py, for this template's
master release workflow ("release"). The build jobs it expects are the targets
in ci/publication.json.
"""
import json
from pathlib import Path
import yaml

CONTEXT = "opencpn-plugins-pr"
MASTER_ONLY = {"branches": {"only": "master"}}
RELEASE_TAIL = ("publication-contracts", "publication-preflight", "stage-publication",
                "catalogue-precheck", "hold-for-publication-approval", "publish-reviewed",
                "catalogue-pr-dry-run", "catalogue-pr-auto")


def workflow_jobs(workflow):
    jobs = {}
    for entry in workflow["jobs"]:
        if isinstance(entry, str):
            jobs[entry] = {"job": entry}
        else:
            job, options = next(iter(entry.items()))
            options = dict(options or {}, job=job)
            name = options.get("name", job)
            assert name not in jobs, f"duplicate job {name}"
            jobs[name] = options
    return jobs


def check(path, settings_path):
    config = yaml.safe_load(path.read_text())
    settings = json.loads(settings_path.read_text())
    defaults = {name: value["default"] for name, value in config["parameters"].items()}
    assert defaults["catalogue_fork"].lower() != "opencpn/plugins"
    assert defaults["catalogue_base"] == "master"

    jobs = workflow_jobs(config["workflows"]["release"])
    # Every job of the master release runs on master only.
    for name, options in jobs.items():
        assert options.get("filters") == MASTER_ONLY, f"{name} must run on master only"
    builds = set(jobs) - set(RELEASE_TAIL)
    assert builds == set(settings["targets"]), (
        f"release build jobs differ from ci/publication.json targets: "
        f"{sorted(builds ^ set(settings['targets']))}")
    # Staging waits for every build, the contracts and the preflight.
    assert set(jobs["stage-publication"]["requires"]) == builds | {
        "publication-contracts", "publication-preflight"}
    # The catalogue is checked before the approval too, without a token,
    # so a catalogue problem stops the release before the upload.
    assert jobs["catalogue-precheck"]["requires"] == ["stage-publication"]
    assert jobs["hold-for-publication-approval"]["type"] == "approval"
    assert jobs["hold-for-publication-approval"]["requires"] == [
        "stage-publication", "catalogue-precheck"]
    assert jobs["publish-reviewed"]["requires"] == ["hold-for-publication-approval"]
    # Phase 1 always follows a publish and never sees a GitHub token.
    assert jobs["catalogue-pr-dry-run"]["requires"] == ["publish-reviewed"]
    # The one approval also opens the upstream PR, after the upload and dry run.
    auto = dict(jobs["catalogue-pr-auto"])
    auto.pop("filters")
    assert auto == {"job": "catalogue-pr-push", "name": "catalogue-pr-auto", "phase": "upstream",
                    "context": CONTEXT, "requires": ["catalogue-pr-dry-run"]}
    # Only the PR push job, after the approval, holds the GitHub token context.
    for name, options in jobs.items():
        if name != "catalogue-pr-auto":
            assert "context" not in options, f"{name} must not have a context"
    for workflow_name, workflow in config["workflows"].items():
        if workflow_name == "release" or not isinstance(workflow, dict):
            continue
        for name, options in workflow_jobs(workflow).items():
            assert options.get("context") != CONTEXT, f"{workflow_name}/{name} must not use {CONTEXT}"
    # The precheck must not replace the reviewed dry run the PR push compares to.
    assert not any("persist_to_workspace" in step for step in config["jobs"]["catalogue-precheck"]["steps"]
                   if isinstance(step, dict))
    print("Release graph, approval, catalogue PR gates and publication.json targets verified")


if __name__ == "__main__":
    ci = Path(__file__).parent
    check(Path(".circleci/config.yml"), ci / "publication.json")
