"""Prometheus metrics that SNMP cannot give: which device is using the line, and how old the backups are.

Per-device traffic comes from the router's connection table, summed by LAN
address. It covers live connections only, so it answers "who is busy now", not
"how much did they use this month". Where the traffic went is deliberately not
exported: a list of every address a household talks to is not something to
keep for weeks.
"""

from __future__ import annotations

import ipaddress
import json
import os
import threading
import time
from collections import defaultdict
from pathlib import Path

from homenoc import backup, inventory
from homenoc.devices import routeros
from homenoc.inventory import Inventory
from homenoc.services import web

BIND = os.environ.get("NOC_EXPORTER_BIND", "127.0.0.1")
PORT = int(os.environ.get("NOC_EXPORTER_PORT", "9117"))
EVERY_S = 30
TOP = int(os.environ.get("NOC_EXPORTER_TOP", "25"))     # a new time series per device: keep it small


# Not is_private, which also covers ranges that are nobody's LAN.
LAN = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")]


def talkers(connections: list[dict], names: dict[str, str]) -> list[tuple[str, int, int, int]]:
    """(device, bytes up, bytes down, connections) per LAN address, busiest first."""
    total: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    for c in connections:
        ip = str(c.get("src-address", ""))
        ip = ip.rsplit(":", 1)[0] if ip.count(":") == 1 else ip     # older versions append the port
        try:
            address = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if not any(address in net for net in LAN):
            continue
        row = total[ip]
        row[0] += int(c.get("orig-bytes") or 0)
        row[1] += int(c.get("repl-bytes") or 0)
        row[2] += 1
    rows = [(names.get(ip, ip), up, down, n) for ip, (up, down, n) in total.items()]
    return sorted(rows, key=lambda r: -(r[1] + r[2]))[:TOP]


def _escape(value: str) -> str:
    return value.replace("\\", r"\\").replace('"', r"\"").replace("\n", " ")


def render(rows: list[tuple[str, int, int, int]], router_up: bool | None, backups: dict[str, dict]) -> str:
    out: list[str] = []

    def metric(name: str, text: str, values: list[tuple[str, float]]) -> None:
        if values:
            out.extend([f"# HELP {name} {text}", f"# TYPE {name} gauge", *(f"{name}{labels} {v}" for labels, v in values)])

    def label(name: str) -> str:
        return f'{{device="{_escape(name)}"}}'

    if router_up is not None:
        metric("noc_router_up", "1 if the last look at the router's connection table worked.", [("", int(router_up))])
    metric("noc_client_sent_bytes", "Bytes sent over the device's live connections.", [(label(r[0]), r[1]) for r in rows])
    metric("noc_client_received_bytes", "Bytes received over the device's live connections.", [(label(r[0]), r[2]) for r in rows])
    metric("noc_client_connections", "Live connections the device opened.", [(label(r[0]), r[3]) for r in rows])
    metric("noc_backup_last_success_timestamp_seconds", "When the device was last backed up.",
           [(label(n), s["last_success"]) for n, s in backups.items() if s.get("last_success")])
    metric("noc_backup_failed", "1 if the device's last backup failed.",
           [(label(n), int(bool(s.get("error")))) for n, s in backups.items()])
    return "\n".join(out) + "\n"


class Exporter:
    def __init__(self, inv: Inventory):
        self.inv, self.rows, self.up = inv, [], None
        self.names = {h.host: h.name for h in inv.all_hosts()}

    def poll(self) -> None:
        try:
            self.rows = talkers(routeros.query(self.inv.router, "/ip firewall connection"), self.names)
            self.up = True
        except Exception as e:      # keep serving the rest
            if self.up is not False:
                print(f"exporter: {e}", flush=True)
            self.rows, self.up = [], False

    def run(self) -> None:
        while True:
            self.poll()
            time.sleep(EVERY_S)

    def metrics(self) -> tuple[str, bytes]:
        path = Path(self.inv.backup.get("dir", "~/home-noc-backups")).expanduser() / backup.STATUS
        try:
            backups = json.loads(path.read_text())
        except (OSError, ValueError):
            backups = {}
        return "text/plain; version=0.0.4; charset=utf-8", render(self.rows, self.up, backups).encode()


def main() -> None:
    exporter = Exporter(inventory.load())
    if exporter.inv.router:
        threading.Thread(target=exporter.run, daemon=True).start()
    print(f"exporter: serving http://{BIND}:{PORT}/metrics", flush=True)
    web.serve(BIND, PORT, {"/metrics": lambda q: exporter.metrics()}).serve_forever()


if __name__ == "__main__":
    main()
