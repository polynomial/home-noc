#!/usr/bin/env python3
"""Fail if the repository contains anything that looks like it came from a real network.

    tools/pii_scan.py              files git tracks, plus new ones it does not ignore
    tools/pii_scan.py --history    also every file in every commit, commit messages, authors and tags

Examples here may only use addresses reserved for documentation, so any other
address is a mistake. Words no pattern can know (names, SSIDs, serial numbers)
go in a private file, one per line, outside the repository: $NOC_DENYLIST or
~/.config/home-noc/denylist.txt. Findings give the place and the rule, never
the text, so the output of a failed run is safe to show.
"""

from __future__ import annotations

import argparse
import ipaddress
import os
import re
import struct
import subprocess
import sys
from pathlib import Path

EXAMPLE_NETS = [ipaddress.ip_network(n) for n in (
    "10.20.0.0/16", "127.0.0.0/8", "0.0.0.0/8", "192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")]
WELL_KNOWN = {"1.1.1.1", "9.9.9.9", "8.8.8.8", "255.255.255.255", "10.0.0.0", "172.16.0.0", "192.168.0.0", "10.0.0.1", "10.0.0.2"}

IPV4 = re.compile(r"(?<![\w.])(\d{1,3}(?:\.\d{1,3}){3})(?!\.?\w)")
MAC = re.compile(r"(?<![0-9a-f:.-])((?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2})(?![0-9a-f:-])", re.I)
IPV6 = re.compile(r"(?<![\w:])([23][0-9a-f]{3}:[0-9a-f:]{4,})", re.I)
EMAIL = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
HOME = re.compile(r"/(?:Users|home)/(\w[\w.-]*)")
KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----\s+[A-Za-z0-9+/=]{40}")
MAIL_OK = re.compile(r"(^|\.)(example\.(com|org|net)|users\.noreply\.github\.com)$|^noreply\.")
PNG_OK = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"sBIT", b"pHYs", b"bKGD"}


def problems(text: str, denied: list[str]) -> list[tuple[int, str]]:
    """(line number, rule) for everything suspicious in a text."""
    found: list[tuple[int, str]] = []

    def at(m: re.Match) -> int:
        return text.count("\n", 0, m.start()) + 1

    for m in IPV4.finditer(text):
        try:
            ip = ipaddress.ip_address(m[1])
        except ValueError:
            continue
        if m[1] not in WELL_KNOWN and not any(ip in net for net in EXAMPLE_NETS):
            found.append((at(m), "IPv4 address outside the documentation ranges"))
    for m in MAC.finditer(text):
        mac = m[1].lower().replace("-", ":")
        if not mac.startswith("00:00:5e:00:53:") and mac != "ff:ff:ff:ff:ff:ff":
            found.append((at(m), "MAC address outside the documentation range"))
    found += [(at(m), "public IPv6 address") for m in IPV6.finditer(text) if not m[1].lower().startswith("2001:db8:")]
    found += [(at(m), "e-mail address") for m in EMAIL.finditer(text)
              if not MAIL_OK.search(m[1].lower()) and not IPV4.fullmatch(m[1])]       # user@address is for ssh
    found += [(at(m), "somebody's home directory") for m in HOME.finditer(text)]
    found += [(at(m), "private key") for m in KEY.finditer(text)]
    lower = text.lower()
    for n, word in enumerate(denied, 1):
        start = lower.find(word)
        while start >= 0:
            end = start + len(word)
            whole = not (word[0].isalnum() and lower[start - 1 : start].isalnum()) and not (
                word[-1].isalnum() and lower[end : end + 1].isalnum())
            if whole:
                found.append((text.count("\n", 0, start) + 1, f"private word (denylist line {n})"))
            start = lower.find(word, end)
    return found


def png_extras(data: bytes) -> list[str]:
    """Chunks in a PNG that carry text, dates or camera data, or trailing bytes."""
    extras, i = [], 8
    while i + 8 <= len(data):
        size, kind = struct.unpack(">I4s", data[i : i + 8])
        if kind not in PNG_OK:
            extras.append(kind.decode(errors="replace"))
        i += size + 12
        if kind == b"IEND":
            break
    return extras + (["data after the image"] if i != len(data) else [])


def check(where: str, data: bytes, denied: list[str]) -> list[str]:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return [f"{where}: PNG metadata: {x}" for x in png_extras(data)]
    if data[:3] == b"\xff\xd8\xff" or data[:4] in (b"RIFF", b"GIF8", b"%PDF", b"PK\3\4"):
        return [f"{where}: binary format this scanner cannot check; use PNG or SVG"]
    return [f"{where}:{line}: {rule}" for line, rule in problems(data.decode(errors="replace"), denied)]


def git(*args: str) -> bytes:
    return subprocess.run(["git", *args], check=True, capture_output=True).stdout


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--history", action="store_true")
    parser.add_argument("--require-denylist", action="store_true", help="fail if there is no private word list")
    args = parser.parse_args()

    listfile = Path(os.environ.get("NOC_DENYLIST", "~/.config/home-noc/denylist.txt")).expanduser()
    denied: list[str] = []
    if listfile.exists():
        denied = [ln.split("\t")[-1].strip().lower() for ln in listfile.read_text().splitlines() if ln.strip() and ln[0] != "#"]
    elif args.require_denylist:
        sys.exit(f"pii-scan: no private word list at {listfile}")

    found: list[str] = []
    names = git("ls-files", "-z", "--cached", "--others", "--exclude-standard").decode().split("\0")
    paths = [Path(n) for n in names if n]
    for path in paths:
        if path.is_file():
            found += check(str(path), path.read_bytes(), denied)
    found += [f"file name {n}" for n in range(1, len(paths) + 1) if problems(str(paths[n - 1]), denied)]
    scanned = f"{len(paths)} files"

    if args.history:
        seen: set[str] = set()
        for line in git("rev-list", "--all", "--objects").decode().splitlines():
            sha, _, name = line.partition(" ")
            if sha in seen or git("cat-file", "-t", sha).strip() != b"blob":
                continue
            seen.add(sha)
            found += check(f"blob {sha[:10]} ({name})", git("cat-file", "blob", sha), denied)
            if problems(name, denied):
                found.append(f"blob {sha[:10]}: its file name")
        commits = git("rev-list", "--all").decode().split()
        for sha in commits:
            found += check(f"commit {sha[:10]}", git("show", "-s", "--format=%an%n%ae%n%cn%n%ce%n%B", sha), denied)
            zones = set(git("show", "-s", "--format=%ad %cd", "--date=format:%z", sha).decode().split())
            if zones != {"+0000"}:
                found.append(f"commit {sha[:10]}: its time zone says where it was written; commit with TZ=UTC")
        refs = git("for-each-ref", "--format=%(refname)%0a%(taggeremail)%0a%(contents)", "refs/tags", "refs/heads")
        found += check("refs", refs, denied)
        scanned += f", {len(seen)} blobs, {len(commits)} commits"

    print("\n".join(found) or f"pii-scan: clean ({scanned}, {len(denied)} private words)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
