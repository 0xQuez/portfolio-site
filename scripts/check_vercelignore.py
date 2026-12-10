#!/usr/bin/env python3
"""Fail when a tracked file that is not part of the public site would be deployed.

Vercel uploads every file that .vercelignore does not exclude, so repo tooling
and internal data added to the repo get served publicly unless someone
remembers to exclude them. This check makes that forgetting fail CI.

Every tracked file is one of:
  - site:     a page or an asset the pages use (root HTML, img/, fonts/, root images)
  - non-site: repo tooling and internal data: dotfiles and dot-folders, plus the
              top-level paths listed in NON_SITE below with a reason
A non-site file outside dot-paths must be excluded by .vercelignore; a site file must not be.
A tracked file that is neither fails as unclassified, so a new kind of file is
classified on purpose.

.vercelignore is read with git's ignore semantics (the same ones Vercel uses),
so negation (!) and allowlists are handled correctly.

Run: python3 scripts/check_vercelignore.py
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERCELIGNORE = ROOT / ".vercelignore"

SITE_EXTENSIONS = (".html", ".css", ".js", ".webp", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico",
                   ".avif", ".woff", ".woff2", ".ttf", ".otf", ".mp4", ".webm", ".pdf", ".txt", ".xml")
SITE_ROOT_DOCS = {"README.md"}  # repo docs; Vercel does not serve it (404 on production)

# Top-level paths that are repo tooling or internal data and must be excluded by .vercelignore.
# pattern -> why
NON_SITE = {
    "scripts": "repo tooling and generators",
    "diagrams": "diagram sources, renderer and manifest",
    "stats.json": "generated pipeline stats, not shown on the site",
}


def classify(path: str) -> str | None:
    top = path.split("/", 1)[0]
    if top.startswith(".") or top in NON_SITE:
        return "non-site"  # dotfiles/dot-folders (.github, .gitignore) are config
    if "/" not in path and path in SITE_ROOT_DOCS:
        return "site-doc"
    if "/" not in path and path.endswith(SITE_EXTENSIONS):
        return "site"
    if top in ("img", "fonts") and path.endswith(SITE_EXTENSIONS):
        return "site"
    return None


def git(*args: str, stdin: str | None = None) -> str:
    return subprocess.run(
        ["git", *args], cwd=ROOT, input=stdin, capture_output=True, text=True
    ).stdout


def tracked_files() -> list[str]:
    return sorted(f for f in git("ls-files", "-z").split("\0") if f)


def vercelignored(paths: list[str]) -> set[str]:
    """Paths that .vercelignore excludes, per git's ignore rules."""
    if not VERCELIGNORE.exists():
        return set()
    out = git(
        "-c", f"core.excludesFile={VERCELIGNORE}",
        "check-ignore", "--no-index", "-v", "-n", "-z", "--stdin",
        stdin="\0".join(paths) + "\0",
    )
    fields = out.split("\0")
    ignored = set()
    for i in range(0, len(fields) - 3, 4):
        _source, _line, pattern, path = fields[i : i + 4]
        if pattern and not pattern.startswith("!"):
            ignored.add(path)
    return ignored


def main() -> int:
    files = tracked_files()
    ignored = vercelignored(files)
    problems = []
    for f in files:
        kind = classify(f)
        if kind == "non-site" and f not in ignored and not f.startswith("."):
            problems.append(f"{f}: not part of the site but deployed; exclude it in .vercelignore")
        elif kind in ("site", "site-doc") and f in ignored:
            problems.append(f"{f}: site file is excluded by .vercelignore; the site would lose it")
        elif kind is None:
            problems.append(f"{f}: unclassified; if it is tooling or internal data, add its top-level "
                            f"path to NON_SITE here and exclude it in .vercelignore")
    if problems:
        print("Deploy exclusions are wrong:")
        for p in problems:
            print(f"  {p}")
        return 1
    print(f"ok: {len(files)} tracked files; all non-site files are excluded from Vercel, all site files are deployed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
