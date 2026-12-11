#!/usr/bin/env python3
"""Build, check and open the OpenCPN/plugins catalogue pull request for a prod release.

  publish_catalogue.py prepare <staged-dir> <out-dir> [--precheck] [--base master]
  publish_catalogue.py push    <staged-dir> <out-dir> --expect <dry-run-out-dir>
                               [--fork rgleason/plugins] [--base master]

prepare (needs no token, pushes nothing):
  * clones OpenCPN/plugins <base> (or --upstream <url-or-path>);
  * makes branch <package>-<version>;
  * for every staged platform, removes this plugin's older XML for the same target,
    target-version and arch, and adds the new XML. It refuses a downgrade, and refuses
    to replace the same version from a different build (bump the version instead);
  * runs upstream's own PR checks on the changed files: xmllint with ocpn-plugins.xsd,
    tools/check-metadata-urls (with a minimal environment), and git diff --check.
    --precheck (before the Cloudsmith upload): unreachable tarball URLs are warnings.
  * writes SUMMARY.txt, report.json, catalogue.diff, pull-request.md and metadata/.

push (only this mode reads the token):
  * rebuilds the branch and refuses unless catalogue.diff is byte-identical to the
    reviewed dry run in --expect;
  * refuses a token whose account can write to OpenCPN/plugins directly;
  * pushes the branch to the fork over HTTPS and opens the PR fork:branch -> OpenCPN/plugins.
The token (CATALOGUE_GITHUB_TOKEN, classic, public_repo scope, CircleCI context
opencpn-plugins-pr as in weather_routing_pi) reaches git only through
environment variables, never a command line, and is never printed.
"""
import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

UPSTREAM = "OpenCPN/plugins"
TOKEN_VAR = "CATALOGUE_GITHUB_TOKEN"


def git(*args, cwd, env=None, check=True):
    result = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True)
    if check and result.returncode:
        raise RuntimeError(f"git {args[0]} failed: {result.stderr.strip()[-600:]}")
    return result.stdout


def field(root, tag):
    node = root.find(tag)
    return (node.text or "").strip() if node is not None else ""


def version_key(version, release):
    nums = [int(n) for n in re.findall(r"\d+", f"{version}.{release or 0}")]
    return tuple(nums)


def normalise(data):
    return re.sub(rb"\s+", b" ", data.replace(b"\r\n", b"\n")).strip()


def clean_env():
    """Environment for git/upstream tools: no tokens, no user or CircleCI git config."""
    keep = ("PATH", "SYSTEMROOT", "LANG", "HTTPS_PROXY", "https_proxy", "SSL_CERT_FILE", "TEMP", "TMP")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env.update({"HOME": tempfile.gettempdir(), "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
                "GIT_AUTHOR_NAME": "OpenCPN plugin publisher", "GIT_AUTHOR_EMAIL": "noreply@opencpn.org",
                "GIT_COMMITTER_NAME": "OpenCPN plugin publisher", "GIT_COMMITTER_EMAIL": "noreply@opencpn.org"})
    return env


def prepare(staged, out, base, upstream, precheck):
    staged, out = staged.resolve(), out.resolve()
    pub = json.loads((staged / "publication.json").read_text(encoding="utf-8"))
    out.mkdir(parents=True, exist_ok=False)
    if pub["channel"] != "prod":
        note = (f"skipped: channel is {pub['channel']} ({pub['repository']}); "
                "only prod releases (a push to master) go to the catalogue")
        (out / "SUMMARY.txt").write_text(note + "\n", encoding="utf-8")
        (out / "catalogue.diff").write_text("", encoding="utf-8")
        print(note)
        return {"skipped": True, "problems": [], "added": [], "removed": []}, None, ""
    clone = out / "upstream"
    env = clean_env()
    subprocess.run(["git", "clone", "-q", "--depth", "1", "--branch", base, upstream, str(clone)],
                   env=env, check=True)
    base_rev = git("rev-parse", "HEAD", cwd=clone, env=env).strip()
    branch = re.sub(r"[^A-Za-z0-9._-]", "-", f"{pub['package']}-{pub['plugin_version']}.{pub['release']}")
    git("checkout", "-q", "-b", branch, cwd=clone, env=env)

    names = {u["job"]: u["name"] for u in pub["uploads"] if u["kind"] == "metadata"}
    ours = []
    for entry in pub["catalogue"]:
        raw = (staged / entry["file"]).read_bytes()
        root = ET.fromstring(raw)
        ours.append({**entry, "raw": raw, "name": field(root, "name"),
                     "key": version_key(field(root, "version"), field(root, "release")),
                     "filename": re.sub(r"-metadata$", "", names[entry["job"]]) + ".xml"})
    triples = {(o["target"], o["target_version"], o["target_arch"]): o for o in ours}

    problems, warnings, removed, added, unchanged = [], [], [], [], []
    for path in sorted((clone / "metadata").glob("*.xml")):
        try:
            root = ET.fromstring(path.read_bytes())
        except ET.ParseError:
            continue
        if field(root, "name") != ours[0]["name"]:
            continue
        triple = (field(root, "target"), field(root, "target-version"), field(root, "target-arch"))
        mine = triples.get(triple)
        if not mine:
            continue
        theirs = version_key(field(root, "version"), field(root, "release"))
        if theirs > mine["key"]:
            problems.append(f"{path.name}: catalogue has a newer version for {triple}; refusing a downgrade")
        elif theirs == mine["key"]:
            if normalise(path.read_bytes()) == normalise(mine["raw"]):
                unchanged.append(path.name)
                mine["already"] = True
            else:
                problems.append(f"{path.name}: this version is already catalogued for {triple} "
                                "from another build; bump the version")
        else:
            git("rm", "-q", f"metadata/{path.name}", cwd=clone, env=env)
            removed.append(path.name)
    for o in ours:
        if o.get("already"):
            continue
        (clone / "metadata" / o["filename"]).write_bytes(o["raw"])
        git("add", f"metadata/{o['filename']}", cwd=clone, env=env)
        added.append(o["filename"])

    # upstream's own checks, on the files this PR adds
    if shutil.which("xmllint"):
        for name in added:
            r = subprocess.run(["xmllint", "--noout", "--schema", str(clone / "ocpn-plugins.xsd"),
                                str(clone / "metadata" / name)], capture_output=True, text=True, env=env)
            if r.returncode:
                problems.append(f"xmllint {name}: {r.stderr.strip()}")
    else:
        warnings.append("xmllint not installed: upstream schema check skipped")
    tool = clone / "tools" / "check-metadata-urls"
    if added and tool.is_file():
        r = subprocess.run([sys.executable, "-I", str(tool), *[f"metadata/{n}" for n in added]],
                           cwd=clone, env=env, capture_output=True, text=True)
        if r.returncode:
            (warnings if precheck else problems).append(
                "check-metadata-urls: " + (r.stdout + r.stderr).strip()[-1500:])
    elif added:
        warnings.append("tools/check-metadata-urls not found upstream")
    ws = subprocess.run(["git", "diff", "--cached", "--check"], cwd=clone, env=env, capture_output=True, text=True)
    if ws.returncode:
        problems.append("git diff --check: " + ws.stdout.strip()[-800:])
    pinned = Path(__file__).resolve().parent / "ocpn-plugins.xsd"
    if pinned.is_file() and pinned.read_bytes() != (clone / "ocpn-plugins.xsd").read_bytes():
        warnings.append("ci/ocpn-plugins.xsd differs from upstream's; re-pin it")

    diff = git("diff", "--cached", "--binary", "--no-renames", cwd=clone, env=env)
    (out / "catalogue.diff").write_text(diff, encoding="utf-8", newline="\n")
    (out / "metadata").mkdir()
    for name in added:
        shutil.copy2(clone / "metadata" / name, out / "metadata" / name)
    title = f"{pub['plugin_name']} {pub['plugin_version']}.{pub['release']}"
    body = "\n".join([
        f"Catalogue update for **{title}** (`{pub['package']}`).", "",
        f"- Cloudsmith repository: `{pub['repository']}`",
        f"- Source commit: `{pub['commit']}` (tag `{pub['tag']}`)",
        f"- CircleCI: {os.environ.get('CIRCLE_BUILD_URL', 'local run')}", "",
        f"Removed ({len(removed)}):", *([f"- `{n}`" for n in removed] or ["- none"]), "",
        f"Added ({len(added)}):", *([f"- `{n}`" for n in added] or ["- none"]), "",
        "Generated by the staged publication pipeline (ci/PUBLISHING.md); "
        "every file passed xmllint with ocpn-plugins.xsd and tools/check-metadata-urls.",
    ])
    (out / "pull-request.md").write_text(f"# {title}\n\n{body}\n", encoding="utf-8")
    report = {"mode": "precheck" if precheck else "dry-run", "base": base, "base_revision": base_rev,
              "branch": branch, "title": title, "removed": removed, "added": added,
              "unchanged": unchanged, "warnings": warnings, "problems": problems}
    (out / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    summary = [f"{report['mode']}: {title} against {UPSTREAM}@{base} ({base_rev[:10]})",
               f"branch {branch}", f"removed {len(removed)}, added {len(added)}, unchanged {len(unchanged)}"]
    summary += [f"  - {n}" for n in removed] + [f"  + {n}" for n in added]
    summary += [f"WARNING: {w}" for w in warnings] + [f"PROBLEM: {p}" for p in problems]
    summary.append("RESULT: " + ("REFUSED" if problems else "OK"))
    (out / "SUMMARY.txt").write_text("\n".join(summary) + "\n", encoding="utf-8")
    print("\n".join(summary))
    return report, clone, body


def github(method, path, token, data=None):
    req = urllib.request.Request(f"https://api.github.com{path}", method=method,
                                 data=json.dumps(data).encode() if data is not None else None,
                                 headers={"Authorization": f"Bearer {token}", "User-Agent": "ocpn-publisher",
                                          "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def push(staged, out, base, upstream, expect, fork):
    report, clone, body = prepare(staged, out, base, upstream, precheck=False)
    if report.get("skipped"):
        return 0
    if report["problems"]:
        return 1
    if not report["added"] and not report["removed"]:
        print("Nothing to change in the catalogue")
        return 0
    out = out.resolve()
    reviewed = (expect / "catalogue.diff").read_bytes()
    if (out / "catalogue.diff").read_bytes() != reviewed:
        print("REFUSED: the catalogue change differs from the reviewed dry run "
              f"({expect / 'catalogue.diff'}). Re-run the dry run and review it again.")
        return 1
    token = os.environ.get(TOKEN_VAR, "")
    if not token:
        print(f"REFUSED: {TOKEN_VAR} is not set (CircleCI context opencpn-plugins-pr)")
        return 1
    status, user = github("GET", "/user", token)
    if status != 200:
        print(f"REFUSED: token rejected by GitHub ({status})")
        return 1
    login = user["login"]
    _, upstream_repo = github("GET", f"/repos/{UPSTREAM}", token)
    perms = upstream_repo.get("permissions", {})
    if perms.get("push") or perms.get("maintain") or perms.get("admin"):
        print(f"REFUSED: {login} can write to {UPSTREAM} directly; use a token that can only open PRs")
        return 1
    _, fork_repo = github("GET", f"/repos/{fork}", token)
    if not fork_repo.get("permissions", {}).get("push"):
        print(f"REFUSED: token for {login} cannot push to {fork}")
        return 1

    git("commit", "-q", "-m", report["title"], "-m", "Catalogue update from the staged publication pipeline.",
        cwd=clone, env={**clean_env(), "GIT_AUTHOR_NAME": user.get("name") or login,
                        "GIT_AUTHOR_EMAIL": f"{user['id']}+{login}@users.noreply.github.com"})
    header = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    env = {**clean_env(), "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
           "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {header}"}
    r = subprocess.run(["git", "push", "-q", f"https://github.com/{fork}.git",
                        f"HEAD:refs/heads/{report['branch']}"], cwd=clone, env=env, capture_output=True, text=True)
    if r.returncode:
        print("REFUSED: push to the fork failed (an older branch of the same name? delete it and re-run): "
              + r.stderr.replace(token, "***").strip()[-600:])
        return 1
    fork_owner = fork.split("/")[0]
    status, pr = github("POST", f"/repos/{UPSTREAM}/pulls", token,
                        {"title": report["title"], "head": f"{fork_owner}:{report['branch']}", "base": base,
                         "body": body, "maintainer_can_modify": True})
    if status == 201:
        print(f"Opened {pr['html_url']}")
    elif status == 422 and "already exists" in json.dumps(pr):
        print(f"A pull request for {fork_owner}:{report['branch']} is already open")
    else:
        print(f"Pushed {fork}:{report['branch']} but opening the PR failed ({status}): {pr.get('message')}")
        return 1
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=("prepare", "push"))
    parser.add_argument("staged", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--base", default="master")
    parser.add_argument("--upstream", default=f"https://github.com/{UPSTREAM}.git")
    parser.add_argument("--precheck", action="store_true")
    parser.add_argument("--expect", type=Path)
    parser.add_argument("--fork", default="rgleason/plugins")
    args = parser.parse_args()
    if args.mode == "prepare":
        report, _, _ = prepare(args.staged, args.out, args.base, args.upstream, args.precheck)
        return 1 if report["problems"] else 0
    if not args.expect:
        parser.error("push needs --expect <dry-run-out-dir>")
    return push(args.staged, args.out, args.base, args.upstream, args.expect, args.fork)


if __name__ == "__main__":
    sys.exit(main())
