#!/usr/bin/env python3
"""Render diagram HTML to trimmed 2x PNGs and record what each PNG was rendered from.

Usage:
  python3 diagrams/render.py            re-render every diagrams/<name>.html that already has img/<name>.png
  python3 diagrams/render.py NAME ...   render the named diagrams (use this to add a new one)

After rendering, diagrams/manifest.json holds the SHA-256 of each source HTML.
scripts/check_diagrams.py (run in CI) fails when a source changed without a re-render.
Chrome is found via $CHROME, then google-chrome / chromium / chromium-browser / chrome
on PATH, then the macOS app path.
"""
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

from PIL import Image, ImageChops

MAC_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
CHROME_NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome")
ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "diagrams"
OUT = ROOT / "img"
MANIFEST = SRC / "manifest.json"
W, H, SCALE = 900, 3000, 2


def find_chrome() -> str:
    candidates = [os.environ.get("CHROME")] + [shutil.which(n) for n in CHROME_NAMES] + [MAC_CHROME]
    for c in candidates:
        if c and os.path.exists(c):
            return c
    sys.exit("Chrome not found: set $CHROME or put google-chrome/chromium on PATH")


def source_hash(name: str) -> str:
    return hashlib.sha256((SRC / f"{name}.html").read_bytes()).hexdigest()


def read_manifest() -> dict:
    return json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {}


def update_manifest(names) -> None:
    manifest = read_manifest()
    for name in names:
        manifest[name] = source_hash(name)
    manifest = {n: h for n, h in manifest.items() if (SRC / f"{n}.html").exists() and (OUT / f"{n}.png").exists()}
    MANIFEST.write_text(json.dumps(dict(sorted(manifest.items())), indent=2) + "\n")


def render(chrome: str, src: pathlib.Path, name: str) -> None:
    OUT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        shot = pathlib.Path(td) / f"{name}.png"
        subprocess.run(
            [chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars",
             f"--window-size={W},{H}", f"--force-device-scale-factor={SCALE}",
             f"--screenshot={shot}", "--virtual-time-budget=3000", src.as_uri()],
            check=True, capture_output=True)
        im = Image.open(shot).convert("RGB")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        box = ImageChops.difference(im, bg).getbbox()
        if box:
            pad = 6
            im = im.crop((max(box[0] - pad, 0), max(box[1] - pad, 0),
                          min(box[2] + pad, im.width), min(box[3] + pad, im.height)))
        dest = OUT / f"{name}.png"
        gray = im.convert("L").convert("RGB")
        if ImageChops.difference(im, gray).getbbox() is None:
            im = im.convert("L")
        im.save(dest, optimize=True)
        print(f"{dest.name}  {im.width}x{im.height}")


if __name__ == "__main__":
    names = sys.argv[1:] or sorted(p.stem for p in SRC.glob("*.html") if (OUT / f"{p.stem}.png").exists())
    chrome = find_chrome()
    for n in names:
        render(chrome, SRC / f"{n}.html", n)
    update_manifest(names)
