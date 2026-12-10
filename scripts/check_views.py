#!/usr/bin/env python3
"""Headless-Chrome check of index.html's two views. stdlib only; needs Chrome.

Loads the site from a local server and asserts, after the page's scripts run:
  /index.html               -> home view visible, work view hidden, title "christian vazquez"
  /index.html#work-history  -> work view visible, home view hidden, title "work history - christian vazquez"
and that every <main> landmark has a unique aria-label.

Chrome is found via $CHROME, then google-chrome / chromium on PATH.
Run: python3 scripts/check_views.py
"""
import functools
import http.server
import os
import pathlib
import shutil
import subprocess
import sys
import threading
from html.parser import HTMLParser

ROOT = pathlib.Path(__file__).resolve().parents[1]
CHROME_NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome")

CASES = [
    ("/index.html", "home", "christian vazquez"),
    ("/index.html#work-history", "work", "work history - christian vazquez"),
]


class Dom(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title = ""
        self._in_title = False
        self.hidden = {}
        self.mains = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "title":
            self._in_title = True
        if tag == "main":
            self.mains.append(a.get("aria-label", "").strip())
        if a.get("id") in ("view-home", "view-work"):
            self.hidden[a["id"]] = "hidden" in a

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data


def find_chrome() -> str:
    for c in [os.environ.get("CHROME")] + [shutil.which(n) for n in CHROME_NAMES]:
        if c and os.path.exists(c):
            return c
    sys.exit("Chrome not found: set $CHROME or put google-chrome/chromium on PATH")


def dump_dom(chrome: str, url: str) -> Dom:
    out = subprocess.run(
        [chrome, "--headless=new", "--no-sandbox", "--disable-gpu",
         "--virtual-time-budget=3000", "--dump-dom", url],
        check=True, capture_output=True, text=True, timeout=60).stdout
    dom = Dom()
    dom.feed(out)
    return dom


def main() -> int:
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    handler = functools.partial(Quiet, directory=str(ROOT))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    chrome = find_chrome()
    problems = []
    for path, view, title in CASES:
        dom = dump_dom(chrome, base + path)
        want_hidden = {"view-home": view != "home", "view-work": view != "work"}
        if dom.title.strip() != title:
            problems.append(f"{path}: title is {dom.title.strip()!r}, want {title!r}")
        if dom.hidden != want_hidden:
            problems.append(f"{path}: hidden state is {dom.hidden}, want {want_hidden}")
        if "" in dom.mains or len(set(dom.mains)) != len(dom.mains):
            problems.append(f"{path}: <main> landmarks need unique aria-labels, got {dom.mains}")
    server.shutdown()
    if problems:
        print("View check failed:")
        for p in problems:
            print(f"  {p}")
        return 1
    print(f"ok: {len(CASES)} views render with the right title and visibility; <main> landmarks are named")
    return 0


if __name__ == "__main__":
    sys.exit(main())
