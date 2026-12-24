"""MikroTik RouterOS over SSH.

RouterOS can serialise any table to JSON (7.13 and later), so there is no need
for the API service, its plaintext password, or a client library:

    :put [:serialize to=json [/ip dhcp-server lease print as-value]]
"""

from __future__ import annotations

import datetime as dt
import json
import re

from homenoc import ssh
from homenoc.inventory import Host


def query(router: Host, path: str, *, how: str = "print as-value") -> list[dict]:
    out = ssh.run(router, f":put [:serialize to=json [{path} {how}]]").decode(errors="replace").strip()
    if not out:
        return []
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        raise ssh.DeviceError(f"{router.name}: {path} did not return JSON (RouterOS 7.13 or later is needed): "
                              f"{out.splitlines()[0][:120]}") from None
    return data if isinstance(data, list) else [data]


def duration(value: str) -> str:
    """Undo a RouterOS quirk: to=json writes a time value of a day or more as a date after 1970-01-01."""
    if not re.match(r"\d{4}-\d\d-\d\d ", value):
        return value
    span = dt.datetime.fromisoformat(value) - dt.datetime(1970, 1, 1)
    hours, minutes = span.seconds // 3600, span.seconds % 3600 // 60
    return f"{span.days}d {hours}h {minutes}m"


def resource(router: Host) -> dict:
    r = query(router, "/system resource", how="get")[0]
    return {**r, "uptime": duration(r["uptime"])}


def leases(router: Host) -> list[dict]:
    return query(router, "/ip dhcp-server lease")


def bridge_hosts(router: Host) -> list[dict]:
    return query(router, "/interface bridge host")


def arp(router: Host) -> list[dict]:
    return query(router, "/ip arp")


def interface_stats(router: Host) -> list[dict]:
    return query(router, "/interface", how="print stats as-value")


def ports(router: Host) -> list[dict]:
    """Link state of every ethernet/SFP port, joined with its error counters."""
    script = (":foreach i in=[/interface ethernet find] do={"
              ":put [:serialize to=json [/interface ethernet monitor $i once as-value]]}")
    out = ssh.run(router, script).decode(errors="replace")
    stats = {s["name"]: s for s in interface_stats(router)}
    found = []
    for line in out.splitlines():
        if line.strip():
            port = json.loads(line)
            found.append({**port, "stats": stats.get(port.get("name"), {})})
    return found


def export(router: Host) -> str:
    """The running configuration. RouterOS hides passwords and keys unless asked not to."""
    return ssh.run(router, "/export", timeout=120).decode(errors="replace").replace("\r\n", "\n")
