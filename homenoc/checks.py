"""Is the network healthy? Run before and after every change.

This detects; it does not revert. Pair it with RouterOS safe mode or
`nixos-rebuild switch --rollback` (see docs/restore.md).
"""

from __future__ import annotations

import datetime as dt
import platform
import re
import secrets
import socket
import struct
import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from homenoc.devices import routeros
from homenoc.inventory import Host, Inventory
from homenoc.ssh import DeviceError


@dataclass
class Check:
    name: str
    ok: bool
    detail: str


def ping(host: str, count: int = 1, wait: int = 1) -> float | None:
    """Best round trip in ms, or None. Uses ping(8), so it needs no privileges."""
    # -W is milliseconds on macOS and seconds on Linux.
    limit = str(wait * 1000 if platform.system() == "Darwin" else wait)
    try:
        p = subprocess.run(["ping", "-n", "-c", str(count), "-i", "0.3", "-W", limit, host],
                           capture_output=True, text=True, timeout=count * (wait + 1) + 3)
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return None
    times = [float(t) for t in re.findall(r"time[=<]([\d.]+)", p.stdout)]
    return min(times) if times else None


def ping_all(hosts: list[Host], count: int = 2) -> dict[str, float | None]:
    with ThreadPoolExecutor(32) as pool:
        return dict(zip([h.name for h in hosts], pool.map(lambda h: ping(h.host, count), hosts), strict=True))


def dns_query(server: str, name: str, timeout: float = 3) -> bool:
    """Ask one server for an A record directly, so a cached or fallback resolver cannot hide a failure."""
    ident = secrets.randbits(16)
    question = b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0" + struct.pack(">HH", 1, 1)
    packet = struct.pack(">HHHHHH", ident, 0x0100, 1, 0, 0, 0) + question
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        try:
            s.connect((server, 53))
            s.send(packet)
            reply = s.recv(4096)
        except OSError:
            return False
    if len(reply) < 12:
        return False
    rid, flags, _, answers = struct.unpack(">HHHH", reply[:8])
    return rid == ident and flags & 0x000F == 0 and answers > 0


def http_ok(url: str, timeout: float = 8) -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return True, f"HTTP {r.status}"
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}"
    except (OSError, ValueError) as e:
        return False, str(getattr(e, "reason", e))


def _ping_check(label: str, host: str) -> Check:
    ms = ping(host, 3)
    return Check(label, ms is not None, f"{ms:.1f} ms" if ms is not None else "no reply")


def _root_bridge(router: Host) -> Check:
    bridges = routeros.query(router, "/interface bridge monitor [find]", how="once as-value")
    bad = [b for b in bridges if b.get("root-bridge") is False]
    if bad:
        return Check("spanning tree root", False,
                     f"another switch ({bad[0].get('root-bridge-id', '?')}) is root; lower the router's bridge priority")
    return Check("spanning tree root", True, "the router is the root bridge")


def _loops(router: Host) -> Check:
    rows = routeros.query(router, "/log", how='print as-value where message~"looped packet"')
    clock = routeros.query(router, "/system clock", how="get")[0]
    now = dt.datetime.fromisoformat(f"{clock['date']} {clock['time']}")
    recent = []
    for r in rows:
        try:
            if now - dt.datetime.fromisoformat(r["time"]) < dt.timedelta(hours=1):
                recent.append(r)
        except ValueError:      # entries from today may carry only a time
            recent.append(r)
    if recent:
        port = recent[-1]["message"].split(":")[0]
        return Check("switching loops", False, f"{len(recent)} looped-packet warnings in the last hour, latest on {port}")
    return Check("switching loops", True, "no looped-packet warnings in the last hour")


def run(inv: Inventory) -> list[Check]:
    jobs: list[tuple[str, Callable[[], Check]]] = []
    if inv.router:
        r = inv.router
        jobs.append((f"ping {r.name}", lambda: _ping_check(f"ping {r.name}", r.host)))
        jobs.append(("router DNS", lambda: (lambda ok: Check(
            "router DNS", ok, "resolves example.com" if ok else f"{r.host} did not answer for example.com"))(
                dns_query(r.host, "example.com"))))
        jobs.append(("spanning tree root", lambda: _root_bridge(r)))
        jobs.append(("switching loops", lambda: _loops(r)))
    for h in [*inv.switches, *filter(None, (inv.unifi, inv.monitor))]:
        jobs.append((f"ping {h.name}", lambda h=h: _ping_check(f"ping {h.name}", h.host)))
    for target in inv.internet:
        name = target.get("name", target.get("host", target.get("url", "?")))
        if "url" in target:
            jobs.append((name, lambda t=target, n=name: Check(n, *http_ok(t["url"]))))
        else:
            jobs.append((name, lambda t=target, n=name: _ping_check(n, t["host"])))
    for url in (inv.monitor.extra.get("urls", []) if inv.monitor else []):
        jobs.append((url, lambda u=url: Check(u, *http_ok(u))))

    def guarded(job: tuple[str, Callable[[], Check]]) -> Check:
        try:
            return job[1]()
        except (DeviceError, KeyError, ValueError, IndexError) as e:
            return Check(job[0], False, str(e) or type(e).__name__)

    with ThreadPoolExecutor(16) as pool:
        return list(pool.map(guarded, jobs))
