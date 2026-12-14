#!/usr/bin/env python3
"""Headless-Chrome check of index.html's single-page layout. stdlib only; needs Chrome.

Loads the site from a local server over the Chrome DevTools protocol and asserts,
after the page's scripts and load animations have run:
  /index.html               -> one <main>, work history collapsed inline, title "christian vazquez"
  click "work history"      -> the jobs list expands inline under its subheader, title
                               "work history - christian vazquez", URL gains #work-history
  click again               -> it collapses again, title and URL go back
  /index.html#work-history  -> work history expanded inline on load
  click projects / collectibles -> their sub-lists open
  no subheader arrows (.mark), no old #view-work / #btn-back, every <main> has a unique aria-label
  no console errors, uncaught exceptions or failed requests

Chrome is found via $CHROME, then google-chrome / chromium on PATH.
Run: python3 scripts/check_views.py
"""
import base64
import functools
import http.server
import json
import os
import pathlib
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from html.parser import HTMLParser

ROOT = pathlib.Path(__file__).resolve().parents[1]
CHROME_NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome")
HOME_TITLE = "christian vazquez"
WORK_TITLE = "work history - christian vazquez"
TAGLINE = ("b.s. in software engineering. experience in sales, marketing and community growth. "
           "but i prefer the term spellcaster.")


class Dom(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title = ""
        self._in_title = False
        self.mains = []
        self.ids = {}
        self.marks = 0
        self.jobs_in_home = False
        self._stack = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "title":
            self._in_title = True
        if tag == "main":
            self.mains.append(a.get("aria-label", "").strip())
        if "id" in a:
            self.ids[a["id"]] = {"tag": tag, "hidden": "hidden" in a,
                                 "expanded": a.get("aria-expanded")}
        if "mark" in (a.get("class") or "").split():
            self.marks += 1
        if tag == "ol" and "jobs" in (a.get("class") or "").split():
            self.jobs_in_home = "view-home" in self._stack
        if tag not in ("meta", "link", "br", "img", "input", "hr", "source"):
            self._stack.append(a.get("id") or tag)

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if self._stack:
            self._stack.pop()

    def handle_data(self, data):
        if self._in_title:
            self.title += data


class WS:
    """Minimal WebSocket client (stdlib only) for the DevTools protocol."""

    def __init__(self, url):
        hostport, path = url[len("ws://"):].split("/", 1)
        host, port = hostport.split(":")
        self.sock = socket.create_connection((host, int(port)), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                           "Sec-WebSocket-Version: 13\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += self.sock.recv(4096)
        self.buf = buf.split(b"\r\n\r\n", 1)[1]
        self.next_id = 0
        self.events = []

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise EOFError("devtools socket closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv(self):
        data = b""
        while True:
            b1, b2 = self._read(2)
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            data += self._read(n)
            if b1 & 0x80:
                return json.loads(data)

    def send(self, obj):
        payload = json.dumps(obj).encode()
        mask = os.urandom(4)
        n = len(payload)
        head = bytes([0x81])
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", n)
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def call(self, method, **params):
        self.next_id += 1
        mid = self.next_id
        self.send({"id": mid, "method": method, "params": params})
        while True:
            msg = self.recv()
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})
            self.events.append(msg)

    def evaluate(self, expr):
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in r:
            raise RuntimeError(f"evaluate failed: {r['exceptionDetails']}")
        return r["result"].get("value")


def find_chrome():
    for c in [os.environ.get("CHROME")] + [shutil.which(n) for n in CHROME_NAMES]:
        if c and os.path.exists(c):
            return c
    sys.exit("Chrome not found: set $CHROME or put google-chrome/chromium on PATH")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Browser:
    def __init__(self):
        self.profile = tempfile.TemporaryDirectory()
        port = free_port()
        self.proc = subprocess.Popen(
            [find_chrome(), "--headless=new", "--no-sandbox", "--disable-gpu",
             f"--remote-debugging-port={port}", f"--user-data-dir={self.profile.name}",
             "--window-size=1280,800", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.time() + 30
        while True:
            try:
                pages = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5))
                page = next(p for p in pages if p["type"] == "page")
                break
            except Exception:
                if time.time() > deadline:
                    raise RuntimeError("Chrome DevTools did not start")
                time.sleep(0.2)
        self.ws = WS(page["webSocketDebuggerUrl"])
        for m in ("Page.enable", "Runtime.enable", "Log.enable", "Network.enable"):
            self.ws.call(m)

    def load(self, url):
        self.ws.events.clear()
        self.ws.call("Page.navigate", url=url)
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                msg = self.ws.recv()
            except socket.timeout:
                break
            self.ws.events.append(msg)
            if msg.get("method") == "Page.loadEventFired":
                break
        time.sleep(1.6)  # let the load fade and cascade finish
        self.drain()

    def drain(self):
        self.ws.sock.settimeout(0.3)
        try:
            while True:
                self.ws.events.append(self.ws.recv())
        except (socket.timeout, TimeoutError):
            pass
        finally:
            self.ws.sock.settimeout(30)

    def errors(self):
        self.drain()
        out = []
        for e in self.ws.events:
            m, p = e.get("method"), e.get("params", {})
            if m == "Runtime.exceptionThrown":
                d = p["exceptionDetails"]
                out.append("uncaught exception: " + str(d.get("exception", {}).get("description") or d.get("text")))
            elif m == "Runtime.consoleAPICalled" and p.get("type") in ("error", "assert"):
                out.append("console error: " + " ".join(str(a.get("value", a.get("description"))) for a in p["args"]))
            elif m == "Log.entryAdded" and p["entry"].get("level") == "error":
                out.append("log error: " + p["entry"].get("text", ""))
            elif m == "Network.loadingFailed" and not p.get("canceled"):
                out.append("request failed: " + p.get("errorText", ""))
            elif m == "Network.responseReceived" and p["response"]["status"] >= 400:
                out.append(f"HTTP {p['response']['status']}: {p['response']['url']}")
        return out

    def dom(self):
        html = self.ws.call("DOM.getDocument", depth=-1)
        outer = self.ws.call("DOM.getOuterHTML", nodeId=html["root"]["nodeId"])["outerHTML"]
        dom = Dom()
        dom.feed(outer)
        return dom

    def state(self):
        return self.ws.evaluate("""(() => {
          const vis = id => { const e = document.getElementById(id); return !!e && !e.hidden && getComputedStyle(e).display !== 'none'; };
          const exp = id => document.getElementById(id).getAttribute('aria-expanded');
          return {title: document.title, hash: location.hash, mains: document.querySelectorAll('main').length,
                  work: vis('sub-work'), workExp: exp('btn-work'),
                  projects: vis('sub-projects'), collectibles: vis('sub-collectibles'),
                  marks: document.querySelectorAll('.mark').length,
                  oldView: !!document.getElementById('view-work') || !!document.getElementById('btn-back'),
                  tagline: (() => {
                    const t = document.querySelector('.tagline');
                    if (!t) return null;
                    const name = document.querySelector('h1.name'), nav = document.querySelector('nav[aria-label="sections"]');
                    const shown = el => { let o = 1; for (let e = el; e; e = e.parentElement) o *= +getComputedStyle(e).opacity; return o > 0.99 && getComputedStyle(el).visibility !== 'hidden'; };
                    return {text: t.textContent.trim().replace(/\\s+/g, ' '), tag: t.tagName, spans: t.querySelectorAll('span').length,
                            visible: shown(t),
                            placed: !!(name && nav) && !!(name.compareDocumentPosition(t) & Node.DOCUMENT_POSITION_FOLLOWING)
                                    && !!(t.compareDocumentPosition(nav) & Node.DOCUMENT_POSITION_FOLLOWING)};
                  })()};
        })()""")

    def click(self, sel):
        self.ws.evaluate(f"document.querySelector({json.dumps(sel)}).click()")
        time.sleep(1.2)
        self.drain()

    def close(self):
        self.proc.terminate()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.profile.cleanup()


def check_structure(dom, path, problems):
    if len(dom.mains) != 1:
        problems.append(f"{path}: want exactly one <main>, got {len(dom.mains)}")
    if "" in dom.mains or len(set(dom.mains)) != len(dom.mains):
        problems.append(f"{path}: <main> landmarks need unique aria-labels, got {dom.mains}")
    if dom.marks:
        problems.append(f"{path}: found {dom.marks} subheader arrow(s) (.mark); they should be removed")
    for gone in ("view-work", "btn-back"):
        if gone in dom.ids:
            problems.append(f"{path}: old work-history view element #{gone} is still present")
    if not dom.jobs_in_home:
        problems.append(f"{path}: the .jobs list is not inline inside #view-home")


def main():
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    handler = functools.partial(Quiet, directory=str(ROOT))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    problems = []
    b = Browser()
    try:
        # 1. initial load
        path = "/index.html"
        b.load(base + path)
        check_structure(b.dom(), path, problems)
        s = b.state()
        if s["title"] != HOME_TITLE:
            problems.append(f"{path}: title is {s['title']!r}, want {HOME_TITLE!r}")
        if s["work"] or s["workExp"] != "false":
            problems.append(f"{path}: work history should be collapsed on load, got {s}")
        t = s["tagline"]
        if not t or t["text"] != TAGLINE or t["tag"] != "P" or t["spans"] or not t["visible"] or not t["placed"]:
            problems.append(f"{path}: tagline should be one visible paragraph between the name and the nav after load, got {t}")

        # 2. click work history -> expands inline
        b.click("#btn-work")
        s = b.state()
        label = "click work history"
        if not (s["work"] and s["workExp"] == "true" and s["mains"] == 1):
            problems.append(f"{label}: work history did not expand inline, got {s}")
        if s["title"] != WORK_TITLE or s["hash"] != "#work-history":
            problems.append(f"{label}: title/hash are {s['title']!r}/{s['hash']!r}, want {WORK_TITLE!r}/'#work-history'")

        # 3. click again -> collapses
        b.click("#btn-work")
        s = b.state()
        if s["work"] or s["workExp"] != "false" or s["title"] != HOME_TITLE or s["hash"]:
            problems.append(f"click work history again: did not collapse cleanly, got {s}")

        # 4. projects and collectibles still open
        for key in ("projects", "collectibles"):
            b.click(f"#btn-{key}")
            if not b.state()[key]:
                problems.append(f"click {key}: sub-list did not open")
            b.click(f"#btn-{key}")
            if b.state()[key]:
                problems.append(f"click {key} again: sub-list did not close")

        for err in b.errors():
            problems.append(f"{path}: {err}")

        # 5. direct /#work-history link
        path = "/index.html#work-history"
        b.load(base + path)
        check_structure(b.dom(), path, problems)
        s = b.state()
        if not (s["work"] and s["workExp"] == "true" and s["mains"] == 1):
            problems.append(f"{path}: work history should expand inline on load, got {s}")
        if s["title"] != WORK_TITLE:
            problems.append(f"{path}: title is {s['title']!r}, want {WORK_TITLE!r}")
        for err in b.errors():
            problems.append(f"{path}: {err}")
    finally:
        b.close()
        server.shutdown()

    if problems:
        print("View check failed:")
        for p in problems:
            print(f"  {p}")
        return 1
    print("ok: single <main>; work history expands inline on click and on /#work-history and "
          "collapses again; projects/collectibles open; tagline paragraph visible under the name; "
          "no subheader arrows; no console or request errors")
    return 0


if __name__ == "__main__":
    sys.exit(main())
