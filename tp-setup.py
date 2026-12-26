#!/usr/bin/env python3
"""Set up the TP template's CI release pipeline in other plugins, and check them.

Run from anywhere; testplugin_pi is the folder this script is in. For each plugin
folder given:

  1. Refuses plugins the pipeline is not for (Shipdriver template, no git, no
     GitHub origin) and, with --copy, a plugin with uncommitted changes.
  2. Checks LONG_DESCRIPTION in CMakeLists.txt for trailing whitespace, which
     the catalogue rejects; with --copy, strips it before copying.
  3. With --copy, runs tp-copy (tp-copy.bat on Windows, tp-copy.sh elsewhere)
     in the plugin folder, which must be next to testplugin_pi. --armhf yes
     adds build jobs the template dropped to the plugin's config.yml: Debian
     armhf (12, 13), Ubuntu 22.04 and Flatpak 22.08; --armhf no leaves them out.
     Android is built for arm64 only. --android no leaves it out, for a plugin
     that doesn't work there; its next release also removes its old Android
     entries from the catalogue. Without these options, a plugin already on this
     pipeline keeps the jobs it has.
  4. Checks the plugin as CircleCI will see it:
       - the identity from CMakeLists.txt (ci/plugin_identity.py), and the
         BETA/ALPHA repositories the alpha/beta uploads use
       - the pipeline, build scripts and CMake template files are the
         template's (a difference means: run again with --copy)
       - every ci/ script .circleci/config.yml runs exists
       - the catalogue PR goes through the plugins fork of whoever owns the
         CircleCI project, so the release also works in the author's repository
       - git checks out .bat files with CRLF (.gitattributes)
       - the opencpn-libs submodule commit is the template's or newer
         (older ones lack build fixes; update with mod-update)
       - the plugin's own copy of the tests and config check pass
  5. Prints what is left to do by hand (Cloudsmith, CircleCI), with this
     plugin's names filled in.

Nothing is committed or pushed (the only edit to the plugin's own files is that
whitespace fix). Review with git diff / git status in the plugin.

  python tp-setup.py ../watchdog_pi                 check only
  python tp-setup.py --copy ../watchdog_pi          copy the template, then check
  python tp-setup.py --copy --armhf yes ../pypilot_pi   the same, with the armhf jobs
  python tp-setup.py "../*_pi"                      check several (quoted glob)
"""
import argparse
import glob
import importlib.util
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

TP = Path(__file__).resolve().parent
# Checking must not leave __pycache__ folders in the plugins.
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

# Files the release pipeline and the build jobs need exactly as in the template.
# (config.yml may differ: a plugin can drop build jobs. ci/extras is per plugin.)
TEMPLATE_DIRS = ("ci", "cmake", "msvc", "build-deps")
NOT_TEMPLATE = {"ci/extras/extra_libs.txt", "ci/extras/README.txt", ".circleci/config.yml",
                "ci/RELEASE-PIPELINE.md", "ci/PUBLISHING.md", "ci/ADDING-TO-A-PLUGIN.md"}
SD_TEMPLATE = ("Plugin.cmake",)
# Root files the template dropped; --remove-obsolete removes exactly these.
OBSOLETE = (".travis.yml", "appveyor.yml", "bld.bat", "compile.bat", "make-new-plugin.sh", "submod-up.bat",
            "update_submodule_branch.sh",  # replaced by mod-update.sh
            "bldwin-3264.bat")  # replaced by bldwin.bat and bldwin64.bat
# Folders tp-copy fills from the template; other files in them are listed for review.
COPIED_DIRS = (".circleci", "ci", "cmake", "msvc", "build-deps", "buildosx", "mingw")
# Plugins on the TP template that do not get this pipeline (GitHub repository name).
EXCLUDED = {
    "weather_routing_pi": "has its own release pipeline (the one these scripts came from)",
    "xweather_routing_pi": "has its own release pipeline (weather_routing_pi's)",
    "ocpn_draw_pi": "not Rick's plugin",
    "xgrib_pi": "not Rick's plugin",
}


class Report:
    def __init__(self, name):
        self.name, self.lines, self.failed, self.warned = name, [], False, False
        self.skipped = self.needs_copy = False

    def skip(self, text):
        self.skipped = True
        self.lines.append(f"  skip  {text}")

    def ok(self, text):
        self.lines.append(f"  ok    {text}")

    def warn(self, text):
        self.warned = True
        self.lines.append(f"  WARN  {text}")

    def fail(self, text):
        self.failed = True
        self.lines.append(f"  FAIL  {text}")

    def note(self, text):
        self.lines.append(f"        {text}")


def run(args, cwd, **options):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, **options)


def git(plugin, *args):
    result = run(["git", *args], plugin)
    return result.stdout.strip() if result.returncode == 0 else None


def same_text(a, b):
    try:
        return a.read_bytes().replace(b"\r\n", b"\n") == b.read_bytes().replace(b"\r\n", b"\n")
    except OSError:
        return False


def crlf_scripts():
    """Template .sh files tp-copy would copy with Windows line endings. tp-copy copies
    from this working tree, and bash (CircleCI, Git Bash) fails on CRLF scripts."""
    copied = list(TP.glob("*.sh")) + [f for d in COPIED_DIRS for f in (TP / d).rglob("*.sh")]
    return sorted(f.relative_to(TP).as_posix() for f in copied
                  if f.is_file() and b"\r\n" in f.read_bytes())


# Quoted set() values that become a line of their own in the catalogue XML
# (<description>, cmake/in-files/plugin.xml.in). OpenCPN/plugins refuses XML
# with trailing whitespace, so catalogue-precheck fails on it.
XML_LINE_VALUES = re.compile(r'(set\s*\(\s*(LONG_DESCRIPTION|XML_DESCRIPTION)\s+")([^"]*)(")',
                             re.IGNORECASE)
TRAILING = re.compile(r"[ \t]+(?=\r?\n|$)")


def xml_whitespace(plugin, report, fix):
    """Trailing whitespace in the description lines of CMakeLists.txt; with fix,
    strip it (the only change made to the plugin's CMakeLists.txt)."""
    path = plugin / "CMakeLists.txt"
    with open(path, encoding="utf-8", newline="") as f:
        text = f.read()
    bad = [m for m in XML_LINE_VALUES.finditer(text) if TRAILING.search(m[3])]
    if not bad:
        return
    where = ", ".join(f"{m[2]} line {text.count(chr(10), 0, m.start()) + 1}" for m in bad)
    if not fix:
        report.fail(f"CMakeLists.txt: trailing whitespace in {where}; OpenCPN/plugins "
                    "rejects the catalogue XML (catalogue-precheck fails). Remove it, or run with --copy, "
                    "which strips it")
        return
    fixed = XML_LINE_VALUES.sub(lambda m: m[1] + TRAILING.sub("", m[3]) + m[4], text)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(fixed)
    report.ok(f"CMakeLists.txt: removed trailing whitespace in {where}; "
              "the catalogue rejects it")


# --armhf yes: build jobs the template dropped, for plugins used on 32-bit Raspberry
# Pi and older systems. They are written into the plugin's .circleci/config.yml,
# which stays its only list of build jobs. Debian 11 is not among them: packages its
# builds need are gone from the Debian servers, and one failed build blocks a release.
ARMHF_COMMENT = """\
#   build-debian-armhf-<release>               release: bookworm trixie
#   build-ubuntu-x86_64-jammy
#
# Added to the TP template's jobs by tp-setup.py --armhf yes: the armhf jobs,
# build-ubuntu-x86_64-jammy and Flatpak 22.08.
"""
ARMHF_LINUX_JOBS = """\
    # 32-bit Raspberry Pi OS / Debian.
    build-debian-armhf:
        parameters:
            release: {type: string}
        machine:
            image: ubuntu-2204:current
            resource_class: arm.medium
        environment:
            OCPN_TARGET: << parameters.release >>-armhf
            DOCKER_IMAGE: arm32v7/debian:<< parameters.release >>
            BUILD_FLAGS: -j3
            BUILD_ENV: debian
            BUILD_GTK3: true
            WX_VER: 32
            DEPLOY_USE_ORB: true
        steps:
        - skip-unless-selected
        - checkout
        - run: chmod a+x ci/*.sh
        - run:
            command: ci/circleci-build-ubuntu-docker.sh
            no_output_timeout: 30m
        - deploy-code
    build-ubuntu-x86_64-jammy:
        docker:
        - image: cimg/base:edge-22.04
        environment:
            OCPN_TARGET: jammy
            BUILD_ENV: ubuntu
            BUILD_GTK3: true
            WX_VER: 32
            DEPLOY_USE_ORB: true
        steps:
        - skip-unless-selected
        - checkout
        - run:
            name: "Update apt sources"
            command: |
              echo "deb-src http://us.archive.ubuntu.com/ubuntu/ jammy main" | sudo tee -a /etc/apt/sources.list
              echo "deb-src http://us.archive.ubuntu.com/ubuntu/ jammy-updates main" | sudo tee -a /etc/apt/sources.list
              echo "deb [trusted=yes] https://ppa.launchpadcontent.net/opencpn/opencpn/ubuntu/ jammy main" | sudo tee -a /etc/apt/sources.list
        - run: chmod a+x ci/*.sh
        - run: ci/circleci-build-debian.sh
        - deploy-code
"""


def add_armhf_jobs(text):
    """The template's config.yml (LF line endings) with the --armhf yes jobs added to
    every workflow. Raises ValueError when the template no longer has the expected
    form, so a half-edited config.yml is never written."""
    def edit(pattern, replacement, count):
        nonlocal text
        text, found = re.subn(pattern, replacement, text, flags=re.MULTILINE)
        if found != count:
            raise ValueError(f"--armhf: expected {count} of /{pattern}/ in testplugin_pi's config.yml, "
                             f"found {found}; update add_armhf_jobs in tp-setup.py")
    # The comment at the top that lists the jobs.
    edit(r"sdk: 24\.08 ", "sdk: 22.08 24.08 ", 1)
    edit(r"^(# +release: bookworm trixie forky\n)", lambda m: m[1] + ARMHF_COMMENT, 1)
    # The workflows: alpha, release and beta have filters, "selected" has none.
    edit(r'sdk: \["24\.08", ', 'sdk: ["22.08", "24.08", ', 8)
    edit(r"^( +- )build-debian-arm64:\n( +)name: .*\n +matrix: .*\n( +<<: \*\S+-filters\n)?",
         lambda m: m[0] + f"{m[1]}build-debian-armhf:\n"
                          f"{m[2]}name: build-debian-armhf-<< matrix.release >>\n"
                          f"{m[2]}matrix: {{parameters: {{release: [bookworm, trixie]}}}}\n{m[3] or ''}"
                          f"{m[1]}build-ubuntu-x86_64-jammy" + (f":\n{m[3]}" if m[3] else "\n"), 4)
    edit(r"^( +- )build-debian-arm64\n",
         lambda m: m[0] + f"{m[1]}build-debian-armhf\n{m[1]}build-ubuntu-x86_64-jammy\n", 2)
    # The jobs themselves.
    return text.rstrip("\n") + "\n" + ARMHF_LINUX_JOBS


def remove_android_jobs(text):
    """config.yml (LF line endings) without its Android jobs, in every workflow. Raises
    ValueError when one is left, so a half-edited config.yml is never written."""
    note = "# No Android builds (tp-setup.py --android no).\n"
    text, found = re.subn(r"^#   build-android-.*\n", note, text, flags=re.MULTILINE)
    # Workflow entries, with or without options, and names in "requires" lists.
    text = re.sub(r"^( +)- build-android-[\w-]+(?::\n(?:\1 +\S.*\n)+|\n)", "", text, flags=re.MULTILINE)
    # The jobs themselves: up to the next line indented as little as the job's name.
    text = re.sub(r"^    build-android-[\w-]+:\n(?:(?: {5,}.*)?\n)+", "", text, flags=re.MULTILINE)
    if found != 1 or "build-android-" in text:
        raise ValueError("--android no: testplugin_pi's config.yml no longer has the expected form; "
                         "update remove_android_jobs in tp-setup.py")
    return text


def template_config(armhf, android):
    text = (TP / ".circleci" / "config.yml").read_bytes().decode("utf-8").replace("\r\n", "\n")
    if armhf:
        text = add_armhf_jobs(text)
    return text if android else remove_android_jobs(text)


def jobs_text(armhf, android):
    return f"{'with' if armhf else 'without'} the armhf jobs, {'with' if android else 'without'} Android"


def same_config(a, b):
    """The same configuration, whatever the comments and line endings."""
    def lines(text):
        return [line.rstrip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    return lines(a) == lines(b)


def committed_config(plugin):
    result = subprocess.run(["git", "show", "HEAD:.circleci/config.yml"], cwd=plugin, capture_output=True)
    return result.stdout.decode("utf-8", "replace") if result.returncode == 0 else ""


def wants_armhf(plugin, report, args):
    """--armhf, or without it what the plugin has now."""
    if args.armhf:
        return args.armhf == "yes"
    committed = committed_config(plugin)
    if "skip-unless-selected" in committed:     # already on this pipeline
        return bool(re.search(r"^    build-debian-armhf:", committed, re.MULTILINE))
    if re.search(r"^\s*- build-[\w-]*armhf", committed, re.MULTILINE):
        report.warn("the plugin's committed config.yml builds armhf (32-bit Raspberry Pi), which the template "
                    "does not: use --armhf yes to keep those builds, --armhf no to drop them")
    return False


def wants_android(plugin, args):
    """--android, or without it what the plugin has now (yes, if not on this pipeline yet)."""
    if args.android:
        return args.android == "yes"
    committed = committed_config(plugin)
    return "skip-unless-selected" not in committed or bool(
        re.search(r"^    build-android-", committed, re.MULTILINE))


def write_config(plugin, report, armhf, android):
    path = plugin / ".circleci" / "config.yml"
    crlf = b"\r\n" in path.read_bytes()
    text = template_config(armhf, android)
    path.write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf-8"))
    if armhf:
        report.ok("config.yml: added the armhf, Ubuntu 22.04 and Flatpak 22.08 build jobs (--armhf)")
    if not android:
        report.ok("config.yml: left out the Android build jobs (--android)")


def template_files():
    out = run(["git", "ls-files", *TEMPLATE_DIRS], TP).stdout.split()
    return [f for f in out if f not in NOT_TEMPLATE and not f.endswith((".bak", ".old"))]


def run_tp_copy(plugin, report):
    if plugin.parent != TP.parent:
        report.fail(f"--copy: tp-copy needs the plugin next to testplugin_pi ({TP.parent})")
        return False
    if os.name == "nt":
        args = ["cmd", "/c", str(TP / "tp-copy.bat")]
    else:
        args = ["bash", str(TP / "tp-copy.sh")]
    # tp-copy waits for Enter at each step; answer them.
    result = subprocess.run(args, cwd=plugin, input="\n" * 20, capture_output=True, text=True)
    if result.returncode:
        report.fail(f"tp-copy failed (exit {result.returncode}): {result.stderr.strip()[-300:]}")
        return False
    changed = git(plugin, "status", "--porcelain") or ""
    report.ok(f"tp-copy ran; {len(changed.splitlines())} files changed or added (git status)")
    return True


def check_identity(plugin, report):
    """The identity as the plugin's own ci/plugin_identity.py derives it (locally:
    from the git remote; on CircleCI the project name gives the same)."""
    spec = importlib.util.spec_from_file_location(
        "plugin_identity_" + re.sub(r"\W", "_", plugin.name), plugin / "ci" / "plugin_identity.py")
    module = importlib.util.module_from_spec(spec)
    saved = {k: os.environ.pop(k) for k in list(os.environ) if k.startswith("CIRCLE")}
    try:
        spec.loader.exec_module(module)
        identity = module.identity()
        variables = module.cmake_variables(plugin / "CMakeLists.txt")
    except Exception as error:  # the plugin's file: report, don't crash the batch
        report.fail(f"identity: {error}")
        return None
    finally:
        os.environ.update(saved)
    report.ok(f"identity: {identity['package']}, \"{identity['name']}\", {identity['repository']}")
    report.ok(f"source:   {identity['source']}")
    for name in ("BETA", "ALPHA"):
        if not variables.get(name):
            report.fail(f"CMakeLists.txt: {name} is not set (alpha/beta upload repository suffix)")
    owner_base = identity["repository"].rsplit("-", 1)[0]
    identity["repositories"] = [f"{owner_base}-{variables.get(n) or '?'}" for n in ("ALPHA", "BETA", "PROD")]
    return identity


def check_opencpn_libs(plugin, report):
    """The opencpn-libs commit the plugin records against testplugin_pi's. Older
    commits lack fixes the template's builds rely on (<cstdint> in the API headers,
    SENTENCE::operator+=(unsigned long long) for 32-bit MSVC). Uses testplugin_pi's
    opencpn-libs clone to compare; nothing is fetched."""
    def gitlink(repo, rev):
        # ls-tree: "160000 commit <sha>\tpath"; ls-files -s (the index): "160000 <sha> 0\tpath"
        if rev:
            parts = (git(repo, "ls-tree", rev, "opencpn-libs") or "").split()
            return parts[2] if len(parts) > 2 and parts[0] == "160000" else None
        parts = (git(repo, "ls-files", "-s", "opencpn-libs") or "").split()
        return parts[1] if len(parts) > 1 and parts[0] == "160000" else None
    template = gitlink(TP, "HEAD")
    if template is None:
        report.warn("testplugin_pi has no opencpn-libs submodule: opencpn-libs check skipped")
        return
    mine = gitlink(plugin, None)  # the index: what the next commit records
    if mine is None:
        report.warn("no opencpn-libs submodule; the template builds with it (add it with mod-add-new)")
        return
    libs = TP / "opencpn-libs"
    def ancestor(a, b):
        return run(["git", "merge-base", "--is-ancestor", a, b], libs).returncode
    short = lambda c: c[:7]
    if mine == template:
        report.ok(f"opencpn-libs {short(mine)}: same as testplugin_pi")
    elif ancestor(mine, template) == 0:
        report.warn(f"opencpn-libs {short(mine)} is older than testplugin_pi's {short(template)}: "
                    "builds may fail (missing <cstdint>, 32-bit MSVC link errors); "
                    "run mod-update in the plugin and commit")
    elif ancestor(template, mine) == 0:
        report.ok(f"opencpn-libs {short(mine)}: newer than testplugin_pi's {short(template)}")
    elif run(["git", "cat-file", "-e", mine + "^{commit}"], libs).returncode:
        report.warn(f"opencpn-libs {short(mine)} is unknown to testplugin_pi's clone; "
                    "fetch in testplugin_pi/opencpn-libs and run again, or run mod-update in the plugin")
    else:
        report.warn(f"opencpn-libs {short(mine)} is not on the line of testplugin_pi's {short(template)} "
                    "(a fork or another branch); check it has the template's build fixes, or run mod-update")


def github_owner(plugin, remote):
    match = re.search(r"github\.com[:/]+([^/\s]+)/", git(plugin, "remote", "get-url", remote) or "")
    return match[1] if match else None


def check_catalogue_fork(plugin, report, text):
    """The fork the catalogue PR is pushed to. A fixed one only works for its owner:
    merged into the author's repository, their release would upload to Cloudsmith and
    then fail with "Token cannot push to ..."."""
    setting = re.search(r"^ +catalogue_fork:\n(?: +#.*\n| +type:.*\n)* +default:[ \t]*(\S*)", text, re.MULTILINE)
    if not setting:
        return
    fork = setting[1].strip("\"'")
    if fork:
        report.warn(f"catalogue PR fork is fixed to {fork}: after a PR to the plugin's author, the author's "
                    "releases fail at catalogue-pr-auto; run with --copy (the template uses "
                    "<CircleCI project owner>/plugins)")
    elif "CIRCLE_PROJECT_USERNAME/plugins" not in text:
        report.fail("config.yml: catalogue_fork is empty, but the push step does not fall back to "
                    "$CIRCLE_PROJECT_USERNAME/plugins; run with --copy")
    else:
        report.ok(f"catalogue PR fork: {github_owner(plugin, 'origin')}/plugins (the CircleCI project owner's)")


def check_bat_line_endings(plugin, report):
    """cmd misreads LF-only batch files in a UTF-8 console. tp-copy keeps a plugin's
    own .gitattributes, so the rule may have to be added by hand."""
    if (git(plugin, "check-attr", "eol", "--", "bldwin.bat") or "").endswith(": crlf"):
        report.ok(".gitattributes: .bat files are checked out with CRLF")
    elif (plugin / ".gitattributes").exists():
        report.warn('.gitattributes has no rule for .bat files; add the line "*.bat text eol=crlf"')
    else:
        report.warn(".gitattributes missing (.bat files need CRLF line endings); run with --copy")


def check_files(plugin, report, armhf, android):
    missing, differ = [], []
    for name in template_files():
        target = plugin / name
        if not target.exists():
            missing.append(name)
        elif not same_text(TP / name, target):
            differ.append(name)
    if missing or differ:
        report.needs_copy = True
        report.fail(f"template files: {len(missing)} missing, {len(differ)} different; run with --copy")
        for name in (missing + differ)[:12]:
            report.note(("missing   " if name in missing else "different ") + name)
        if len(missing) + len(differ) > 12:
            report.note(f"... and {len(missing) + len(differ) - 12} more")
    else:
        report.ok("pipeline, build scripts and CMake template files match testplugin_pi")
    config = plugin / ".circleci" / "config.yml"
    if not config.is_file():
        report.fail(".circleci/config.yml missing")
        return
    text = config.read_text(encoding="utf-8")
    variants = [(a, b) for a in (True, False) for b in (True, False)]
    has = next((v for v in variants if same_config(text, template_config(*v))), None)
    if has == (armhf, android):
        report.ok(f"config.yml is testplugin_pi's, {jobs_text(armhf, android)}")
    elif has:
        report.needs_copy = True
        report.fail(f"config.yml is {jobs_text(*has)}; for the one {jobs_text(armhf, android)}, run with --copy "
                    f"--armhf {'yes' if armhf else 'no'} --android {'yes' if android else 'no'}")
    else:
        report.warn(".circleci/config.yml differs from testplugin_pi's (fine if build jobs were changed on purpose)")
    scripts = sorted({s.replace("\\", "/") for s in re.findall(r"ci[\\/][\w.-]+\.(?:sh|bat|py)", text)})
    absent = [s for s in scripts if not (plugin / s).is_file()]
    if absent:
        report.fail("config.yml runs scripts that are missing: " + ", ".join(absent))
    else:
        report.ok(f"all {len(scripts)} ci/ scripts config.yml runs are present")
    check_catalogue_fork(plugin, report, text)


def leftovers(plugin, report, remove, armhf, android):
    """List files tp-copy leaves behind; with remove, delete the OBSOLETE ones.
    Nothing else is ever deleted: files the template lacks are often the plugin's own."""
    tracked = set((git(plugin, "ls-files") or "").splitlines())
    obsolete = [f for f in OBSOLETE if (plugin / f).exists()]
    if obsolete and remove:
        in_git = [f for f in obsolete if f in tracked]
        if in_git and run(["git", "rm", "-q", "--", *in_git], plugin).returncode:
            report.fail("--remove-obsolete: git rm failed for " + ", ".join(in_git))
            return
        for f in obsolete:
            if f not in in_git:
                (plugin / f).unlink()
        report.ok("removed obsolete files (staged with git rm): " + ", ".join(obsolete))
    elif obsolete:
        report.warn("obsolete files the template dropped (--remove-obsolete removes them): " + ", ".join(obsolete))

    extra = sorted(f for f in tracked if f.split("/", 1)[0] in COPIED_DIRS and not (TP / f).exists())
    if extra:
        report.note(f"review: {len(extra)} files in the template's folders that the template doesn't have "
                    "(the plugin's own, or old; never removed by this script):")
        for f in extra[:15]:
            report.note("  " + f)
        if len(extra) > 15:
            report.note(f"  ... and {len(extra) - 15} more (git ls-files, compared with testplugin_pi)")

    # The committed config.yml may run the plugin's own jobs, which the template's would drop.
    committed = committed_config(plugin)
    def refs(text):
        return {m.replace("\\", "/") for m in re.findall(r"(?<![\w-])ci[\\/][\w.-]+", text)}
    template_refs = refs(template_config(armhf, android))
    used = sorted(r for r in refs(committed) - template_refs
                  if any(f == r or f.startswith(r + "/") for f in tracked))
    own = [r for r in used if not (TP / r).exists()]
    dropped = [r for r in used if (TP / r).exists()]
    if own:
        report.warn("the plugin's committed config.yml runs its own CI files: " + ", ".join(own)
                    + ". tp-copy replaces config.yml with the template's, which drops those jobs; "
                    "check nothing is lost before committing.")
    if dropped:
        report.note("note: the committed config.yml also runs " + ", ".join(dropped)
                    + ", which the template's config.yml no longer uses (those builds stop).")


def check_tests(plugin, report):
    config = run([sys.executable, "ci/check-publication-config.py"], plugin)
    if config.returncode:
        report.fail("ci/check-publication-config.py: " + (config.stderr.strip().splitlines() or ["?"])[-1])
    else:
        report.ok(config.stdout.strip().splitlines()[-1])
    tests = run([sys.executable, "-m", "unittest", "discover", "-s", "ci/tests"], plugin)
    summary = [line for line in tests.stderr.splitlines() if line.startswith("Ran ")]
    if tests.returncode:
        report.fail("ci/tests failed: " + (tests.stderr.strip().splitlines() or ["?"])[-1])
    else:
        report.ok(f"ci/tests pass ({summary[-1][4:] if summary else 'ok'})")


def manual_steps(identity, author):
    owner, repo = identity["source"].rstrip("/").rsplit("/", 2)[-2:]
    alpha, beta, prod = identity["repositories"]
    steps = [
        f"Cloudsmith: repositories {alpha}, {beta} and {prod} exist; "
        f"the CLOUDSMITH_API_KEY account can write to them.",
        f"CircleCI project {owner}/{repo}: followed (set up), with environment variable CLOUDSMITH_API_KEY.",
        "CircleCI Project Settings > Advanced: 'Pass secrets to builds from forked pull requests' off.",
        "CircleCI Organization Settings > Contexts > opencpn-plugins-pr: project restriction includes this project; "
        f"its CATALOGUE_GITHUB_TOKEN can push to {owner}/plugins, a fork of OpenCPN/plugins.",
        "Commit and push to a branch other than master: all builds run and the alpha is uploaded.",
    ]
    if author and author.lower() != owner.lower():
        steps.append(f"If {author} (remote upstream) will also release this pipeline after a PR, {author} needs: "
                     f"a fork {author}/plugins of OpenCPN/plugins; a CircleCI context opencpn-plugins-pr with a "
                     f"CATALOGUE_GITHUB_TOKEN that can push to it; and a CLOUDSMITH_API_KEY that can write to "
                     f"{alpha}, {beta} and {prod}.")
    return steps


def setup(plugin, args):
    report = Report(plugin.name)
    if not (plugin / "CMakeLists.txt").is_file():
        report.skip("no CMakeLists.txt: not a plugin folder")
        return report, None
    if any((plugin / name).exists() for name in SD_TEMPLATE) or not (plugin / "cmake" / "PluginConfigure.cmake").exists():
        report.skip("not on the TP template (Shipdriver template or other): this pipeline is not for it")
        return report, None
    if git(plugin, "rev-parse", "--git-dir") is None:
        report.fail("not a git repository")
        return report, None
    origin = git(plugin, "remote", "get-url", "origin") or ""
    if "github.com" not in origin:
        report.skip(f"origin is not a GitHub repository: {origin or 'none'}")
        return report, None
    repo = re.sub(r"\.git$", "", origin.rstrip("/")).rsplit("/", 1)[-1]
    for name in {repo, plugin.name}:
        if name in EXCLUDED:
            report.skip(f"excluded from the rollout: {EXCLUDED[name]}")
            return report, None
    # The identity must come from CMakeLists.txt before anything is copied.
    spec = importlib.util.spec_from_file_location("tp_identity", TP / "ci" / "plugin_identity.py")
    tp_identity = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tp_identity)
    try:
        variables = tp_identity.cmake_variables(plugin / "CMakeLists.txt")
        for name in ("PACKAGE", "COMMON_NAME", "CLOUDSMITH_USER", "PROD"):
            tp_identity.required(variables, name)
    except ValueError as error:
        report.fail(f"{error}; fix CMakeLists.txt first (compare it with testplugin_pi's)")
        return report, None
    armhf = wants_armhf(plugin, report, args)
    android = wants_android(plugin, args)
    if args.copy:
        if git(plugin, "status", "--porcelain", "--untracked-files=no"):
            report.fail("--copy: the plugin has uncommitted changes; commit or stash them first, "
                        "so the template's changes can be reviewed on their own")
            return report, None
        xml_whitespace(plugin, report, fix=True)
        if not run_tp_copy(plugin, report):
            return report, None
        if armhf or not android:
            write_config(plugin, report, armhf, android)
    else:
        xml_whitespace(plugin, report, fix=False)
    leftovers(plugin, report, args.remove_obsolete, armhf, android)
    check_opencpn_libs(plugin, report)  # tp-copy doesn't touch the submodule
    check_bat_line_endings(plugin, report)
    if not (plugin / "ci" / "plugin_identity.py").is_file():
        report.needs_copy = True
        report.fail("ci/plugin_identity.py missing: the release pipeline is not copied yet; run with --copy")
        return report, None
    identity = check_identity(plugin, report)
    check_files(plugin, report, armhf, android)
    if not args.no_tests:
        check_tests(plugin, report)
    return report, identity


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("plugins", nargs="+", help="plugin folders; a quoted glob such as \"../*_pi\" works")
    parser.add_argument("--copy", action="store_true", help="run tp-copy in each plugin first")
    parser.add_argument("--armhf", choices=("yes", "no"),
                        help="yes: also build Debian armhf (12, 13), Ubuntu 22.04 and Flatpak 22.08; "
                             "no: don't (default: as the plugin has it)")
    parser.add_argument("--android", choices=("yes", "no"),
                        help="yes: build Android arm64; no: don't, and the next release removes the plugin's Android "
                             "entries from the catalogue (default: as the plugin has it, else yes)")
    parser.add_argument("--remove-obsolete", action="store_true",
                        help="remove the root files the template dropped (" + ", ".join(OBSOLETE) + ") with git rm")
    parser.add_argument("--no-tests", action="store_true", help="skip ci/tests and the config check (faster)")
    args = parser.parse_args()
    try:
        template_config(True, False)
    except ValueError as error:
        parser.error(str(error))

    folders = []
    for pattern in args.plugins:
        matches = sorted(glob.glob(pattern)) if any(c in pattern for c in "*?[") else [pattern]
        folders += [Path(m).resolve() for m in matches if Path(m).is_dir() and Path(m).resolve() != TP]
    if not folders:
        parser.error("no plugin folders found")
    if not args.no_tests:
        try:
            import yaml  # noqa: F401  (ci/check-publication-config.py needs it)
        except ImportError:
            parser.error("PyYAML is needed for the config check: python -m pip install PyYAML "
                         "(or use --no-tests)")

    crlf = crlf_scripts()
    if crlf:
        print(("REFUSED: " if args.copy else "WARN: ") + "these template scripts in testplugin_pi have Windows "
              "(CRLF) line endings, which bash can't run; tp-copy would copy them as they are:")
        for f in crlf:
            print("  " + f)
        print("Convert them to LF (in the editor, or: dos2unix <file>) and run again.\n")
        if args.copy:
            return 1

    results = []
    for plugin in folders:
        print(f"== {plugin.name}", flush=True)
        report, identity = setup(plugin, args)
        print("\n".join(report.lines))
        if identity and not report.failed:
            print("  To do by hand:")
            for step in manual_steps(identity, github_owner(plugin, "upstream")):
                print(f"    [ ] {step}")
        results.append(report)
        print()

    print("Summary")
    for report in results:
        state = ("skip" if report.skipped else "FAIL" if report.failed and not report.needs_copy
                 else "copy" if report.needs_copy else "WARN" if report.warned else "ready")
        print(f"  {state:6} {report.name}")
    print("  (ready: set up, do the steps by hand; copy: run with --copy; skip: not for this pipeline)")
    if args.copy:
        print("\nNothing was committed. In each plugin: review with git status / git diff, compare "
              "CMakeLists.txt with testplugin_pi's, then commit (tp-add.bat adds the template files).")
    return 1 if any(r.failed and not r.skipped for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
