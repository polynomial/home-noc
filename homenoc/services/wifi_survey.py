"""Hourly record of every Wi-Fi network in range: who is on which channel, and how loud.

`python -m homenoc.services.wifi_survey` does one scan with iw(8) and appends
one JSON line to scans/YYYY-MM.jsonl. The dashboard draws the history.

A list of neighbouring access points is enough to look up a street address in
public databases. Treat the data, and screenshots of the page, as private.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

DIR = Path(os.environ.get("WIFI_SURVEY_DIR", "/var/lib/home-noc/wifi"))
KEEP_MONTHS = 12


def channel(freq: int) -> tuple[str, int | None]:
    """(band, channel) for a centre frequency in MHz."""
    if freq == 2484:
        return "2.4", 14
    if 2412 <= freq <= 2472:
        return "2.4", (freq - 2407) // 5
    if 5150 <= freq <= 5895:
        return "5", (freq - 5000) // 5
    if 5925 < freq <= 7125:
        return "6", (freq - 5950) // 5
    return "?", None


def parse_scan(text: str) -> list[dict]:
    """Networks from `iw dev X scan`, loudest first."""
    networks = []
    for block in re.split(r"^BSS ", text, flags=re.M)[1:]:
        def field(pattern: str, block: str = block) -> str | None:
            m = re.search(pattern, block, re.M)
            return m[1].strip() if m else None

        freq, signal = field(r"^\s*freq: ([\d.]+)"), field(r"^\s*signal: (-?[\d.]+)")
        if not freq or not signal:
            continue
        band, ch = channel(round(float(freq)))
        auth = field(r"^\s*\* Authentication suites: (.+)$") or ""
        if re.search(r"^\s*RSN:", block, re.M):
            security = "WPA3" if "SAE" in auth and "PSK" not in auth else "WPA2/3" if "SAE" in auth else "WPA2"
        elif re.search(r"^\s*WPA:", block, re.M):
            security = "WPA"
        else:
            security = "WEP" if "Privacy" in (field(r"^\s*capability: (.+)$") or "") else "open"
        ssid = field(r"^\s*SSID:(.*)$") or ""
        networks.append({
            "bssid": block[:17].lower(), "ssid": "" if set(ssid) <= set("\\x0") else ssid,
            "band": band, "ch": ch, "dbm": round(float(signal)), "sec": security})
    return sorted(networks, key=lambda n: -n["dbm"])


def interface() -> str:
    if name := os.environ.get("WIFI_SURVEY_INTERFACE"):
        return name
    out = subprocess.run(["iw", "dev"], capture_output=True, text=True, check=True).stdout
    m = re.search(r"Interface (\S+)", out)
    if not m:
        sys.exit("wifi-survey: no Wi-Fi interface found")
    return m[1]


def scan() -> list[dict]:
    name = interface()
    subprocess.run(["ip", "link", "set", name, "up"], check=False)
    p = None
    for _ in range(4):      # "Device or resource busy" while the client itself is scanning
        p = subprocess.run(["iw", "dev", name, "scan"], capture_output=True, text=True, timeout=60)
        if p.returncode == 0:
            return parse_scan(p.stdout)
        time.sleep(5)
    sys.exit(f"wifi-survey: scan on {name} failed: {p.stderr.strip()}")


def save(networks: list[dict], when: float | None = None, root: Path = DIR) -> Path:
    when = time.time() if when is None else when
    folder = root / "scans"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{dt.datetime.fromtimestamp(when, dt.UTC):%Y-%m}.jsonl"
    with path.open("a") as f:
        f.write(json.dumps({"t": int(when), "nets": networks}, separators=(",", ":")) + "\n")
    for old in sorted(folder.glob("*.jsonl"))[:-KEEP_MONTHS]:
        old.unlink()
    return path


def history(days: float, root: Path = DIR) -> dict:
    now = time.time()
    since, scans = now - days * 86400, []
    first = f"{dt.datetime.fromtimestamp(since, dt.UTC):%Y-%m}"
    for path in sorted((root / "scans").glob("*.jsonl")):
        if path.stem < first:
            continue
        for line in path.read_text().splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue        # half-written line after a power cut
            if entry["t"] >= since:
                scans.append(entry)
    return {"now": now, "from": since, "scans": scans}


def main() -> None:
    networks = scan()
    print(f"wifi-survey: {len(networks)} networks, saved to {save(networks)}")


if __name__ == "__main__":
    main()
