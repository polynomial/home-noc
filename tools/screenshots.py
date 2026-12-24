#!/usr/bin/env python3
"""Regenerate docs/images from the demo. No screenshot in this repository shows a real network.

Needs Chrome or Chromium: $CHROME, or found on PATH or in /Applications.
"""

from __future__ import annotations

import base64
import fcntl
import html
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "images"
PORT = 8479
sys.path.insert(0, str(ROOT))
from tools.pii_scan import PNG_OK  # noqa: E402

CHROME = os.environ.get("CHROME") or next(filter(None, (
    shutil.which("chromium"), shutil.which("google-chrome"), "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")))
ENV = {**os.environ, "TZ": "Europe/London", "LANG": "en_GB.UTF-8", "CLICOLOR_FORCE": "1", "PYTHONPATH": str(ROOT)}
PAGES = {
    "dashboard": ("", 1040, 850),
    "power": ("power/", 1040, 1470),
    "lights": ("lights/", 1040, 690),
    "wifi": ("wifi/", 1040, 1180),
}
GIT = ["git", "-c", "color.ui=always"]
COLOURS = {"31": "#e5534b", "32": "#3fb950", "33": "#d9a020", "34": "#58a6ff", "36": "#56b6c2", "90": "#8b949e",
           "1": "#fff;font-weight:700"}


def strip(path: Path) -> None:
    """Drop every PNG chunk that is not needed to draw the picture."""
    data = path.read_bytes()
    out, i = data[:8], 8
    while i < len(data):
        size, kind = struct.unpack(">I4s", data[i : i + 8])
        if kind in PNG_OK:
            out += data[i : i + size + 12]
        i += size + 12
    path.write_bytes(out)


class Chrome:
    """Chrome over its debugging pipe: the command line has no way to choose the locale on every system."""

    def __enter__(self) -> Chrome:
        self.profile = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        ours, theirs = os.pipe(), os.pipe()

        def pipes() -> None:        # Chrome reads commands from descriptor 3 and answers on 4
            source, sink = (fcntl.fcntl(fd, fcntl.F_DUPFD, 20) for fd in (ours[0], theirs[1]))
            os.dup2(source, 3)
            os.dup2(sink, 4)

        self.process = subprocess.Popen(
            [CHROME, "--headless=new", "--disable-gpu", "--no-first-run", "--remote-debugging-pipe",
             f"--user-data-dir={self.profile.name}", "about:blank"],
            env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, preexec_fn=pipes, pass_fds=(3, 4))
        os.close(ours[0])
        os.close(theirs[1])
        self.out, self.inp, self.n = os.fdopen(ours[1], "wb", 0), os.fdopen(theirs[0], "rb"), 0
        return self

    def __exit__(self, *_: object) -> None:
        self.process.kill()
        self.process.wait()
        self.profile.cleanup()

    def call(self, method: str, session: str | None = None, **params: object) -> dict:
        self.n += 1
        message = {"id": self.n, "method": method, "params": params} | ({"sessionId": session} if session else {})
        self.out.write(json.dumps(message).encode() + b"\0")
        while True:
            raw = bytearray()
            while (c := self.inp.read(1)) != b"\0":
                if not c:
                    sys.exit("Chrome stopped")
                raw += c
            answer = json.loads(raw)
            if answer.get("id") == self.n:
                if "error" in answer:
                    sys.exit(f"{method}: {answer['error']['message']}")
                return answer["result"]

    def shoot(self, url: str, name: str, width: int, height: int, dark: bool) -> None:
        target = self.call("Target.createTarget", url="about:blank")["targetId"]
        page = self.call("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]
        self.call("Emulation.setLocaleOverride", page, locale="en_GB")
        self.call("Emulation.setDeviceMetricsOverride", page, width=width, height=height, deviceScaleFactor=2, mobile=False)
        self.call("Emulation.setEmulatedMedia", page,
                  features=[{"name": "prefers-color-scheme", "value": "dark" if dark else "light"}])
        self.call("Page.navigate", page, url=url)
        time.sleep(3)
        path = OUT / f"{name}-{'dark' if dark else 'light'}.png"
        path.write_bytes(base64.b64decode(self.call("Page.captureScreenshot", page, format="png")["data"]))
        self.call("Target.closeTarget", targetId=target)
        strip(path)
        print(path.relative_to(ROOT))


def terminal(*commands: str, **env: str) -> str:
    """The demo's real output for each command, as a page that looks like a terminal. `git` runs in the backups."""
    body = []
    for command in commands:
        git = command.startswith("git ")
        argv = GIT + command.split()[1:] if git else [sys.executable, "-m", "homenoc", "--demo", *command.split()[1:]]
        out = subprocess.run(argv, env=ENV | env, cwd=ENV["NOC_DEMO_BACKUPS"] if git else ROOT,
                             capture_output=True, text=True).stdout
        if re.search(r"/(var/folders|Users|home)/", out):
            sys.exit(f"`{command}` printed a path from this computer; not taking that picture")
        text = html.escape(out)
        text = re.sub(r"\x1b\[(\d*)m",
                      lambda m: f'<span style="color:{COLOURS[m[1]]}">' if m[1].strip("0") else "</span>", text)
        body.append(f'<b>$ {command}</b>\n{text}')
    return ("<!doctype html><meta charset=utf-8><style>body{margin:0;padding:20px 24px;background:#0d1117;color:#d6dbe1;"
            "font:14px/1.5 ui-monospace,Menlo,monospace}pre{margin:0;font:inherit}b{color:#fff}</style>"
            "<pre>" + "\n".join(body) + "</pre>")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, Chrome() as chrome:
        # A fixed path: the usual temporary directory has an ID of this computer in its name, and `noc backup` prints it.
        backups = Path("/tmp/home-noc-demo")
        shutil.rmtree(backups, ignore_errors=True)
        ENV["NOC_DEMO_BACKUPS"] = str(backups)
        demo = subprocess.Popen([sys.executable, "-m", "homenoc", "demo", "--port", str(PORT)],
                                env=ENV, stdout=subprocess.DEVNULL)
        try:
            for _ in range(60):
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{PORT}/", timeout=1).close()
                    break
                except OSError:
                    time.sleep(0.5)
            time.sleep(3)
            for name, (path, width, height) in PAGES.items():
                for dark in (False, True):
                    chrome.shoot(f"http://127.0.0.1:{PORT}/{path}", name, width, height, dark)
        finally:
            demo.kill()
        shutil.rmtree(backups, ignore_errors=True)
        svg = Path(tmp, "map.svg")
        subprocess.run([sys.executable, "-m", "homenoc", "--demo", "map", "-o", str(svg)],
                       env=ENV, check=True, capture_output=True)
        shutil.copy(svg, OUT / "map.svg")
        terminal("noc backup")      # the picture is of the run after this one, when one device has changed
        for name, height, commands, env in (
            ("cli", 560, ["noc whereis printer", "noc leases --missing", "noc check"], {}),
            ("backup", 505, ["noc backup", "git log --oneline -p -1 -- gateway"],
             {"NOC_DEMO_EXTRA_CONFIG": "/ip service\nset telnet disabled=yes\n"})):
            page = Path(tmp, f"{name}.html")
            page.write_text(terminal(*commands, **env))
            chrome.shoot(page.as_uri(), name, 860, height, dark=True)
        shutil.rmtree(backups, ignore_errors=True)


if __name__ == "__main__":
    main()
