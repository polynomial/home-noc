"""The inventory: one TOML file that describes the network.

Every tool in this repo, including the NixOS modules, reads the same file, so
an address is written down exactly once. Secrets never go in it: a device that
needs a password points at a file or an environment variable instead.
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_PATHS = ("inventory.toml", "~/.config/home-noc/inventory.toml")
MAC_RE = re.compile(r"^([0-9a-f]{2}:){5}[0-9a-f]{2}$")


class InventoryError(Exception):
    """The inventory is missing or wrong. The message is shown to the user as is."""


def normalise_mac(mac: str) -> str:
    """00-00-5E-.., 0000.5e00.. and short forms like 0:1:2:.. all become 00:00:5e:00:53:01."""
    text = mac.strip().lower()
    parts = re.split(r"[:-]", text)
    if len(parts) == 6 and all(re.fullmatch(r"[0-9a-f]{1,2}", p) for p in parts):
        return ":".join(p.zfill(2) for p in parts)
    digits = re.sub(r"[^0-9a-f]", "", text)
    if len(digits) != 12 or re.search(r"[^0-9a-f.:\-]", text):
        raise InventoryError(f"not a MAC address: {mac!r}")
    return ":".join(digits[i : i + 2] for i in range(0, 12, 2))


@dataclass(frozen=True)
class Host:
    """Anything with an address."""

    name: str
    host: str
    kind: str = "device"
    group: str = "Devices"
    mac: str | None = None
    monitor: bool = True
    user: str | None = None
    ssh_key: str | None = None
    port: int | None = None
    password_file: str | None = None
    password_env: str | None = None
    extra: dict = field(default_factory=dict)

    def password(self) -> str:
        if self.password_env and os.environ.get(self.password_env):
            return os.environ[self.password_env]
        if self.password_file:
            path = Path(self.password_file).expanduser()
            if not path.exists():
                raise InventoryError(f"{self.name}: password_file {path} does not exist")
            if path.stat().st_mode & 0o077:
                raise InventoryError(f"{self.name}: {path} is readable by others; run chmod 600 {path}")
            return path.read_text().strip()
        wanted = f"${self.password_env}" if self.password_env else "password_env or password_file"
        raise InventoryError(f"{self.name}: no password available; set {wanted}")


@dataclass(frozen=True)
class Inventory:
    path: Path
    site: dict
    router: Host | None
    switches: list[Host]
    unifi: Host | None
    monitor: Host | None
    devices: list[Host]
    internet: list[dict]
    backup: dict
    lights: list[Host] = field(default_factory=list)
    lighting: dict = field(default_factory=dict)

    def infrastructure(self) -> list[Host]:
        return [h for h in (self.router, *self.switches, self.unifi, self.monitor) if h]

    def all_hosts(self) -> list[Host]:
        return [*self.infrastructure(), *self.devices, *self.lights]

    def name_for(self, *, mac: str | None = None, ip: str | None = None) -> str | None:
        for h in self.all_hosts():
            if (mac and h.mac == mac) or (ip and h.host == ip):
                return h.name
        return None


_HOST_KEYS = {
    "name", "host", "group", "mac", "monitor", "user", "ssh_key", "port", "password_file", "password_env",
}


def _host(raw: dict, where: str, kind: str, group: str) -> Host:
    for key in ("name", "host"):
        if not raw.get(key):
            raise InventoryError(f"{where}: missing required key '{key}'")
    if "password" in raw:
        raise InventoryError(f"{where}: put the password in a file (password_file) or the environment "
                             "(password_env), not in the inventory")
    known = {k: v for k, v in raw.items() if k in _HOST_KEYS}
    known.setdefault("group", group)
    if kind == "light":
        known.setdefault("monitor", False)      # a bulb that is off at the wall is not an outage
    if known.get("mac"):
        try:
            known["mac"] = normalise_mac(known["mac"])
        except InventoryError as e:
            raise InventoryError(f"{where} ({raw['name']}): {e}") from None
    return Host(kind=kind, extra={k: v for k, v in raw.items() if k not in _HOST_KEYS}, **known)


def parse(data: dict, path: Path) -> Inventory:
    def one(key: str, group: str) -> Host | None:
        return _host(data[key], f"[{key}]", key, group) if key in data else None

    inv = Inventory(
        path=path,
        site=data.get("site", {}),
        router=one("router", "Network"),
        switches=[_host(s, f"[[switch]] #{i}", "switch", "Network") for i, s in enumerate(data.get("switch", []), 1)],
        unifi=one("unifi", "Network"),
        monitor=one("monitor", "Network"),
        devices=[_host(d, f"[[device]] #{i}", "device", "Devices") for i, d in enumerate(data.get("device", []), 1)],
        internet=data.get("internet", []),
        backup=data.get("backup", {}),
        lights=[_host(d, f"[[light]] #{i}", "light", "Lights") for i, d in enumerate(data.get("light", []), 1)],
        lighting=data.get("lights", {}),
    )
    seen: dict[tuple[str, str], str] = {}
    for h in inv.all_hosts():
        for label, value in (("name", h.name.lower()), ("host", h.host), ("mac", h.mac)):
            if value and (label, value) in seen:
                raise InventoryError(f"{label} {value!r} is used by both {seen[label, value]!r} and {h.name!r}")
            if value:
                seen[label, value] = h.name
    return inv


def load(path: str | None = None) -> Inventory:
    candidates = [path] if path else [os.environ.get("NOC_INVENTORY"), *DEFAULT_PATHS]
    for c in filter(None, candidates):
        p = Path(c).expanduser()
        if p.exists():
            try:
                return parse(tomllib.loads(p.read_text()), p)
            except tomllib.TOMLDecodeError as e:
                raise InventoryError(f"{p}: {e}") from None
    raise InventoryError("no inventory found. Copy examples/inventory.toml to inventory.toml and edit it, "
                         "or pass --inventory PATH.")
