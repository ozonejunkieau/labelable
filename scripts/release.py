#!/usr/bin/env python3
"""Release helper for Labelable (stdlib only, so CI can run it without uv).

    scripts/release.py check VERSION     version files and CHANGELOG agree with VERSION (CI runs this on the tag)
    scripts/release.py notes VERSION     print VERSION's CHANGELOG section (the GitHub release notes)
    scripts/release.py release VERSION   bump, check, commit, tag and push  (just release VERSION)

`release` must run on an up-to-date `main` with a clean tree and a `## VERSION`
section in labelable/CHANGELOG.md. It bumps the version files if they are not
already at VERSION (and re-locks), runs lint, format check, type check and
tests, commits "chore(release): bump version to VERSION" and creates an annotated
tag vVERSION. It pushes the tag, which starts .github/workflows/release.yaml
(check, build the images, publish the GitHub release), waits for that run to
succeed, and only then pushes main: the HA add-on store reads the version from
main, so it must not offer a version whose images are not built. Needs gh.
Options: --yes (no confirmation prompt), --no-push (stop after tagging).

VERSION is semver, X.Y.Z or X.Y.Z-suffix (e.g. 0.9.0-rc1, 0.9.0-dev3). The Python
files get the PEP 440 spelling (0.9.0rc1, 0.9.0.dev3).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHANGELOG = ROOT / "labelable" / "CHANGELOG.md"
SEMVER = re.compile(r"^\d+\.\d+\.\d+(-[0-9A-Za-z.]+)?$")

# (path, regex with one group around the version, which spelling the file uses)
VERSION_FILES = [
    ("pyproject.toml", r'(?m)^version = "([^"]*)"', "pep440"),
    ("src/labelable/__init__.py", r'__version__ = "([^"]*)"', "pep440"),
    ("labelable/config.yaml", r'(?m)^version: "([^"]*)"', "semver"),
    ("custom_components/zebra_printer/manifest.json", r'"version": "([^"]*)"', "semver"),
]


def fail(message: str) -> None:
    print(f"release: {message}", file=sys.stderr)
    sys.exit(1)


def pep440(version: str) -> str:
    """0.9.0-dev3 -> 0.9.0.dev3, 0.9.0-rc1 -> 0.9.0rc1, 0.9.0 -> 0.9.0."""
    base, _, suffix = version.partition("-")
    if not suffix:
        return base
    return f"{base}.{suffix}" if suffix.startswith(("dev", "post")) else f"{base}{suffix}"


def spelled(version: str, style: str) -> str:
    return pep440(version) if style == "pep440" else version


def current_versions() -> dict[str, str]:
    found = {}
    for rel, pattern, _style in VERSION_FILES:
        m = re.search(pattern, (ROOT / rel).read_text())
        found[rel] = m.group(1) if m else "<missing>"
    return found


def changelog_section(version: str) -> str:
    """The bullet text under `## VERSION`, up to the next `## ` heading."""
    lines = CHANGELOG.read_text().splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == f"## {version}")
    except StopIteration:
        return ""
    body = []
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        body.append(line)
    return "\n".join(body).strip()


def check(version: str) -> list[str]:
    problems = []
    if not SEMVER.match(version):
        problems.append(f"'{version}' is not X.Y.Z or X.Y.Z-suffix")
        return problems
    for rel, _pattern, style in VERSION_FILES:
        want = spelled(version, style)
        got = current_versions()[rel]
        if got != want:
            problems.append(f"{rel} has {got}, expected {want}")
    section = changelog_section(version)
    if not section:
        problems.append(f"labelable/CHANGELOG.md has no '## {version}' section")
    elif not re.search(r"(?m)^- ", section):
        problems.append(f"labelable/CHANGELOG.md '## {version}' has no '- ' entries")
    return problems


def bump(version: str) -> list[str]:
    changed = []
    for rel, pattern, style in VERSION_FILES:
        path = ROOT / rel
        text = path.read_text()
        m = re.search(pattern, text)
        if not m:
            fail(f"no version found in {rel}")
        want = spelled(version, style)
        if m.group(1) != want:
            path.write_text(text[: m.start(1)] + want + text[m.end(1) :])
            changed.append(rel)
    json.loads((ROOT / "custom_components/zebra_printer/manifest.json").read_text())  # still valid JSON
    return changed


def run(*cmd: str, capture: bool = False) -> str:
    print("+", " ".join(cmd), flush=True)
    result = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=capture)
    if result.returncode != 0:
        if capture:
            sys.stderr.write(result.stdout + result.stderr)
        fail(f"command failed: {' '.join(cmd)}")
    return result.stdout if capture else ""


def git(*args: str) -> str:
    return run("git", *args, capture=True).strip()


def release(version: str, yes: bool, push: bool) -> None:
    if not SEMVER.match(version):
        fail(f"'{version}' is not X.Y.Z or X.Y.Z-suffix")
    tag = f"v{version}"

    # Repository state
    if git("rev-parse", "--abbrev-ref", "HEAD") != "main":
        fail("not on main: merge the release work into main first")
    if git("status", "--porcelain", "--untracked-files=no"):
        fail("working tree has uncommitted changes")
    git("fetch", "--quiet", "--tags", "origin")
    behind = git("rev-list", "--count", "main..origin/main")
    if behind != "0":
        fail(f"main is {behind} commit(s) behind origin/main: pull first")
    if git("tag", "--list", tag):
        fail(f"tag {tag} already exists")

    # Changelog first: a release without notes is a mistake, not a formality
    if not changelog_section(version):
        fail(f"add a '## {version}' section with '- ' entries to labelable/CHANGELOG.md first")

    changed = bump(version)
    if changed:
        print(f"bumped: {', '.join(changed)}")
        run("uv", "lock")
    problems = check(version)
    if problems:
        fail("; ".join(problems))

    # The same gates as CI, plus the type check
    run("uv", "run", "ruff", "check", "src", "tests")
    run("uv", "run", "ruff", "format", "--check", "src", "tests")
    run("uv", "run", "basedpyright", "src")
    run("uv", "run", "pytest", "-q")

    if git("status", "--porcelain", "--untracked-files=no"):
        git("add", "pyproject.toml", "uv.lock", *[rel for rel, _, _ in VERSION_FILES])
        run("git", "commit", "-m", f"chore(release): bump version to {version}")
    else:
        print(f"version files already at {version}: no bump commit")

    last = subprocess.run(
        ["git", "describe", "--tags", "--abbrev=0", "HEAD"], cwd=ROOT, text=True, capture_output=True
    ).stdout.strip()
    log = git("log", "--oneline", f"{last}..HEAD") if last else git("log", "--oneline", "-20")
    ahead = git("rev-list", "--count", "origin/main..main")
    print(f"\nReleasing {tag}: main is {ahead} commit(s) ahead of origin/main.")
    print(f"Commits since {last or 'the start'}:\n{log}\n")
    print(f"Release notes:\n{changelog_section(version)}\n")

    if push and not yes:
        answer = input(f"Type {version} to tag and push main + {tag}: ").strip()
        if answer != version:
            fail("not confirmed; nothing tagged or pushed")

    run("git", "tag", "-a", tag, "-m", f"Labelable {tag}")
    if not push:
        print(f"Tagged {tag} locally. Push {tag}, wait for the Release run to pass, then push main.")
        return

    # Tag first, main last: the HA add-on store reads labelable/config.yaml from
    # main, so main must not announce a version whose images are not built yet.
    run("git", "push", "origin", tag)
    sha = git("rev-parse", f"{tag}^{{commit}}")
    run_id = wait_for_run(sha)
    run("gh", "run", "watch", run_id, "--exit-status", "--interval", "15")
    run("git", "push", "origin", "main")
    print(f"\nReleased {tag}: images built, GitHub release published, main pushed.")


def wait_for_run(sha: str) -> str:
    """The id of the Release workflow run for this commit, once GitHub has started it."""
    import time

    for _ in range(40):
        out = subprocess.run(
            ["gh", "run", "list", "-w", "Release", "-c", sha, "-L", "1"]
            + ["--json", "databaseId", "-q", ".[0].databaseId"],
            cwd=ROOT,
            text=True,
            capture_output=True,
        ).stdout.strip()
        if out:
            return out
        time.sleep(3)
    fail(f"no Release run started for {sha}; main NOT pushed. Check Actions, then git push origin main")
    return ""


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check", "notes"):
        sub.add_parser(name).add_argument("version")
    p = sub.add_parser("release")
    p.add_argument("version")
    p.add_argument("--yes", action="store_true", help="don't ask for confirmation before pushing")
    p.add_argument("--no-push", action="store_true", help="stop after creating the tag")
    args = ap.parse_args()
    version = args.version.removeprefix("v")

    if args.cmd == "check":
        problems = check(version)
        for problem in problems:
            print(f"release check: {problem}", file=sys.stderr)
        if problems:
            sys.exit(1)
        print(f"release check: {version} OK")
    elif args.cmd == "notes":
        section = changelog_section(version)
        if not section:
            fail(f"no '## {version}' section in labelable/CHANGELOG.md")
        print(section)
    else:
        release(version, yes=args.yes, push=not args.no_push)


if __name__ == "__main__":
    main()
