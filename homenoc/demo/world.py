"""The made-up house, and answers to the RouterOS and SSH commands the tools send."""

from __future__ import annotations

import datetime as dt
import json
import random
import tomllib
from pathlib import Path

from homenoc import inventory
from homenoc.inventory import Host, Inventory
from homenoc.ssh import DeviceError

EXAMPLE = Path(__file__).with_name("inventory.toml")      # a link to examples/inventory.toml


def mac(n: str) -> str:
    return f"00:00:5e:00:53:{n}"        # RFC 7042: reserved for documentation


# mac suffix -> (router port, vlan, core-switch port, loft-switch port)
PLUGGED = {
    "02": ("ether2", 10, None, None), "03": ("ether2", 10, "Gi1/0/8", None),
    "04": ("ether2", 10, "Gi1/0/2", None), "10": ("ether3", 10, None, None),
    "20": ("ether2", 10, "Gi1/0/3", None), "31": ("ether2", 10, "Gi1/0/4", None),
    "32": ("ether2", 10, "Gi1/0/5", None), "40": ("ether2", 10, "Gi1/0/8", "Gi1/0/2"),
    "50": ("ether2", 30, "Gi1/0/6", None), "51": ("ether2", 30, "Gi1/0/8", "Gi1/0/3"),
    "60": ("ether2", 10, "Gi1/0/5", None), "61": ("ether2", 10, "Gi1/0/8", "Gi1/0/5"),
    "70": ("ether2", 30, "Gi1/0/5", None), "71": ("ether2", 30, "Gi1/0/5", None),
    "a1": ("ether2", 30, "Gi1/0/8", "Gi1/0/5"), "a2": ("ether2", 30, "Gi1/0/5", None),
}
UNLISTED = {"a1": ("10.20.30.117", "ESP-SENSOR"), "a2": ("10.20.30.118", "robot-vacuum")}
UPLINK = {"core-switch": "Gi1/0/1", "loft-switch": "Gi1/0/1"}


def demo_inventory(**backup: object) -> Inventory:
    data = tomllib.loads(EXAMPLE.read_text())
    data["backup"].update(backup)
    return inventory.parse(data, EXAMPLE)


def _leases(inv: Inventory) -> list[dict]:
    rows = [{"address": h.host, "mac-address": h.mac.upper(), "comment": h.name, "dynamic": False, "status": "bound",
             "last-seen": "2m10s", "server": "iot" if h.host.startswith("10.20.30.") else "lan"}
            for h in inv.all_hosts() if h.mac and h is not inv.router and h.monitor]
    rows += [{"address": h.host, "mac-address": h.mac.upper(), "comment": h.name, "dynamic": False,
              "status": "waiting", "last-seen": "never", "server": "iot"} for h in inv.devices if not h.monitor]
    rows += [{"address": ip, "mac-address": mac(m).upper(), "host-name": name, "dynamic": True, "status": "bound",
              "last-seen": "41s", "server": "iot"} for m, (ip, name) in UNLISTED.items()]
    return rows


def _bridge_hosts() -> list[dict]:
    rows = [{"mac-address": mac(m).upper(), "on-interface": port, "vid": vlan, "local": False}
            for m, (port, vlan, *_) in PLUGGED.items()]
    return [{"mac-address": mac("01").upper(), "on-interface": "bridge", "local": True}, *rows]


PORTS = [
    {"name": "ether1", "status": "no-link", "comment": ""},
    {"name": "ether2", "status": "link-ok", "rate": "1Gbps", "full-duplex": True, "comment": "core-switch"},
    {"name": "ether3", "status": "link-ok", "rate": "1Gbps", "full-duplex": True, "comment": "mon"},
    {"name": "ether4", "status": "no-link", "comment": ""},
    {"name": "ether5", "status": "link-ok", "rate": "100Mbps", "full-duplex": True, "comment": "spare (old cable)"},
    {"name": "sfp1", "status": "link-ok", "rate": "2.5Gbps", "full-duplex": True, "comment": "WAN"},
]
STATS = [
    {"name": "ether1", "rx-byte": 0, "tx-byte": 0},
    {"name": "ether2", "rx-byte": 412_884_120_331, "tx-byte": 1_904_226_004_120, "rx-error": 0, "tx-drop": 0},
    {"name": "ether3", "rx-byte": 9_120_004_551, "tx-byte": 14_002_118_930, "rx-error": 0, "tx-drop": 0},
    {"name": "ether4", "rx-byte": 0, "tx-byte": 0},
    {"name": "ether5", "rx-byte": 88_120_551, "tx-byte": 230_118_930, "rx-error": 1842, "tx-drop": 0},
    {"name": "sfp1", "rx-byte": 1_911_004_551_902, "tx-byte": 409_118_930_220, "rx-error": 0, "tx-drop": 0},
]

EXPORT = """# {stamp} by RouterOS 7.18.2
/interface bridge
add name=bridge priority=0x1000 protocol-mode=rstp vlan-filtering=yes
/interface vlan
add interface=bridge name=lan vlan-id=10
add interface=bridge name=iot vlan-id=30
/ip pool
add name=lan ranges=10.20.0.100-10.20.0.250
add name=iot ranges=10.20.30.100-10.20.30.250
/ip address
add address=10.20.0.1/24 interface=lan
add address=10.20.30.1/24 interface=iot
/ip dhcp-client
add interface=sfp1
/ip dns
set allow-remote-requests=yes servers=1.1.1.1,9.9.9.9
/ip firewall nat
add action=masquerade chain=srcnat out-interface=sfp1
/ppp secret
add name=road-warrior password=not-a-real-password service=l2tp
"""


class World:
    """Stands in for ssh.run."""

    def __init__(self, inv: Inventory):
        self.inv = inv
        self.looped = 0         # looped-packet warnings in the router's log
        self.is_root = True
        self.extra_export = ""
        self.down: set[str] = set()

    def ssh(self, host: Host, command: str, *, timeout: float = 60, stdin: str | None = None) -> bytes:
        if host.name in self.down:
            raise DeviceError(f"{host.name} ({host.host}): Operation timed out")
        if host.kind == "router":
            return self._routeros(command).encode()
        if host.kind == "unifi":
            if command == "sh -s":
                return b"/data/autobackup/autobackup_10.0.1_20260101_0200_1767232800.unf\n"
            return random.Random(1).randbytes(48 * 1024)
        if command.startswith("cat "):
            return (b'{ ... }:\n{\n  networking.hostName = "mon";\n'
                    b'  networking.wireless.networks.example.psk = "not-a-real-password";\n}\n')
        raise DeviceError(f"{host.name}: the demo does not know the command {command!r}")

    def _routeros(self, command: str) -> str:
        now = dt.datetime.now()
        if command == "/export":
            return (EXPORT + self.extra_export).format(stamp=f"{now:%Y-%m-%d %H:%M:%S}").replace("\n", "\r\n")
        if command.startswith(":foreach"):
            return "\n".join(json.dumps(p) for p in PORTS)
        answers = {
            "/system resource": {"board-name": "Example Router", "version": "7.18.2 (stable)", "cpu-load": 7,
                                 "uptime": "1970-02-07 11:04:18", "free-memory": 332_726_272, "total-memory": 536_870_912},
            "/system clock": {"date": f"{now:%Y-%m-%d}", "time": f"{now:%H:%M:%S}"},
            "/ip dhcp-server lease": _leases(self.inv),
            "/interface bridge host": _bridge_hosts(),
            "/interface bridge monitor": {"root-bridge": self.is_root, "root-bridge-id": "0x1000.00:00:5E:00:53:01"},
            "/ip arp": [{"address": r["address"], "mac-address": r["mac-address"]} for r in _leases(self.inv)
                        if r["status"] == "bound"],
            "/log": [{"message": "ether5: bridge RX looped packet - MAC 00:00:5e:00:53:01 -> ff:ff:ff:ff:ff:ff",
                      "time": f"{now:%Y-%m-%d %H:%M:%S}"}] * self.looped,
            "/interface print": STATS,
        }
        for prefix, answer in answers.items():
            if f"[{prefix}" in command:
                return json.dumps(answer)
        raise DeviceError(f"the demo router does not know the command {command!r}")

    def ping(self, host: str, count: int = 1, wait: int = 1) -> float | None:
        names = {h.host: h for h in self.inv.all_hosts()}
        h = names.get(host)
        if h and (h.name in self.down or not h.monitor):
            return None
        rng = random.Random(host)
        base = 9.0 if not h else 0.4 if h.group in ("Network", "Servers", "Computers") else 3.1
        return round(base * rng.uniform(0.7, 1.9), 1)

    def switch_macs(self, switch: str) -> list[tuple[str, int, str]]:
        """(mac, vlan, port) rows of a switch's address table."""
        column = {"core-switch": 2, "loft-switch": 3}[switch]
        rows = [(mac("01"), 10, UPLINK[switch])]
        for m, plug in PLUGGED.items():
            port, vlan = plug[column], plug[1]
            if mac(m) == next(s.mac for s in self.inv.switches if s.name == switch):
                continue
            rows.append((mac(m), vlan, port or UPLINK[switch]))
        return rows
