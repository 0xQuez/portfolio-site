#!/usr/bin/env python3
"""Fail when a rendered diagram PNG is out of date with its HTML source.

A diagram is any diagrams/<name>.html that has a rendered img/<name>.png.
diagrams/manifest.json (written by diagrams/render.py) must hold the SHA-256 of
that source as it was when the PNG was rendered. HTML sources without a PNG
(e.g. diagrams/seats.html once img/seats.png is gone) are not tracked.

Run: python3 scripts/check_diagrams.py   (stdlib only; needs no Chrome)
Fix: python3 diagrams/render.py          (re-renders and updates the manifest)
"""
import hashlib
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = ROOT / "diagrams"
OUT = ROOT / "img"
MANIFEST = SRC / "manifest.json"


def main() -> int:
    manifest = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {}
    names = sorted(p.stem for p in SRC.glob("*.html") if (OUT / f"{p.stem}.png").exists())
    problems = []
    for name in names:
        digest = hashlib.sha256((SRC / f"{name}.html").read_bytes()).hexdigest()
        if name not in manifest:
            problems.append(f"diagrams/{name}.html: img/{name}.png has no entry in diagrams/manifest.json")
        elif manifest[name] != digest:
            problems.append(f"diagrams/{name}.html changed since img/{name}.png was rendered")
    if problems:
        print("Diagram PNGs are stale:")
        for p in problems:
            print(f"  {p}")
        print("Run: python3 diagrams/render.py   (then commit img/ and diagrams/manifest.json)")
        return 1
    print(f"ok: {len(names)} rendered diagrams match their sources ({', '.join(names)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
