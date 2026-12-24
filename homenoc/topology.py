"""Work out what is plugged in where, from what the router and switches have learned.

The router's bridge host table says which router port a MAC was last heard on.
If a managed switch hangs off that port, the switch's own table says which of
its ports, and so on until no further switch is in the way.
"""

from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from homenoc.devices import routeros, tplink
from homenoc.inventory import Host, Inventory, InventoryError, normalise_mac
from homenoc.ssh import DeviceError


@dataclass
class Client:
    mac: str
    name: str
    ip: str | None = None
    vlan: int | None = None
    known: bool = False         # listed in the inventory
    path: list[tuple[str, str]] = field(default_factory=list)  # [(device, port), ...] from the router down


@dataclass
class Snapshot:
    clients: dict[str, Client]
    warnings: list[str]
    router: str
    switches: dict[str, list[tuple[str, str]]]    # switch name -> path from the router
    port_labels: dict[str, str]


def _next_switch(here: str, port: str, tables: dict, macs: dict[str, str], router_macs: set[str],
                 visited: set[str]) -> str | None:
    """The switch plugged directly into `port` of `here`, if any."""
    behind = [s for s, mac in macs.items()
              if s not in visited and s in tables and tables[here].get(mac, (None,))[0] == port]
    for s in behind:
        up = uplink(s, tables, router_macs)
        # Several switches can be chained behind one port. The nearest sees the others on a
        # port other than its uplink; the far ones see the nearest one *through* their uplink.
        if up and all(tables[s].get(macs[t], (None,))[0] not in (None, up) for t in behind if t != s):
            return s
    return behind[0] if len(behind) == 1 else None


def uplink(switch: str, tables: dict, router_macs: set[str]) -> str | None:
    return next((tables[switch][m][0] for m in router_macs if m in tables[switch]), None)


def trace(mac: str, router: str, tables: dict, macs: dict[str, str], router_macs: set[str]) -> list[tuple[str, str]]:
    here, path, visited = router, [], set()
    while True:
        seen = tables[here].get(mac)
        if not seen:
            return path
        port = seen[0]
        if here != router and port == uplink(here, tables, router_macs):
            return path     # this switch only hears it from upstream, so it is not behind this switch
        path.append((here, port))
        visited.add(here)
        nxt = _next_switch(here, port, tables, macs, router_macs, visited)
        if nxt is None or macs[nxt] == mac:
            return path
        here = nxt


def snapshot(inv: Inventory) -> Snapshot:
    if not inv.router:
        raise InventoryError("this needs a [router] in the inventory")
    router, warnings = inv.router, []

    def table(s: Host):
        try:
            return s.name, tplink.mac_table(s)
        except (DeviceError, InventoryError) as e:
            return s.name, e

    with ThreadPoolExecutor(8) as pool:
        f_hosts, f_leases, f_arp, f_ports = (pool.submit(f, router) for f in (
            routeros.bridge_hosts, routeros.leases, routeros.arp, routeros.ports))
        switch_tables = list(pool.map(table, inv.switches))
        hosts, leases, arp, ports = f_hosts.result(), f_leases.result(), f_arp.result(), f_ports.result()

    ip_to_mac = {a["address"]: normalise_mac(a["mac-address"]) for a in arp if a.get("mac-address")}
    by_mac: dict[str, dict] = {}
    for lease in leases:
        # Bound leases win over stale static ones for the same MAC.
        if lease.get("mac-address"):
            mac = normalise_mac(lease["mac-address"])
            if lease.get("status") == "bound" or mac not in by_mac:
                by_mac[mac] = lease
    router_macs = {normalise_mac(h["mac-address"]) for h in hosts if h.get("local")}
    tables: dict[str, dict] = {router.name: {
        normalise_mac(h["mac-address"]): (h["on-interface"], h.get("vid"))
        for h in hosts if not h.get("local") and h.get("on-interface")}}
    macs: dict[str, str] = {}
    for s in inv.switches:
        mac = s.mac or ip_to_mac.get(s.host)
        if mac:
            macs[s.name] = mac
    for name, result in switch_tables:
        if isinstance(result, dict):
            tables[name] = result
        else:
            warnings.append(f"{result}; devices behind it are shown on the router port")

    clients: dict[str, Client] = {}
    inventory_by_mac = {h.mac: h for h in inv.all_hosts() if h.mac}
    inventory_by_ip = {h.host: h for h in inv.all_hosts()}
    mac_to_ip = {m: ip for ip, m in ip_to_mac.items()}
    for mac, (_, vid) in tables[router.name].items():
        lease = by_mac.get(mac, {})
        ip = lease.get("address") if lease.get("status") == "bound" else mac_to_ip.get(mac, lease.get("address"))
        listed = inventory_by_mac.get(mac) or inventory_by_ip.get(ip)
        clients[mac] = Client(
            mac=mac, ip=ip, vlan=vid, known=bool(listed),
            name=listed.name if listed else lease.get("comment") or lease.get("host-name") or mac,
            path=trace(mac, router.name, tables, macs, router_macs))
    labels = {p["name"]: p.get("comment", "") for p in ports}
    return Snapshot(clients, warnings, router.name,
                    {s: trace(m, router.name, tables, macs, router_macs) for s, m in macs.items()}, labels)


def find(snap: Snapshot, what: str) -> list[Client]:
    """Look a client up by MAC, IP address or part of its name."""
    try:
        mac = normalise_mac(what)
        return [snap.clients[mac]] if mac in snap.clients else []
    except InventoryError:
        pass
    exact = [c for c in snap.clients.values() if what in (c.ip, c.name)]
    return exact or [c for c in snap.clients.values() if what.lower() in c.name.lower()]


def tree(snap: Snapshot) -> dict[str, dict[str, list[Client]]]:
    """{device: {port: [clients plugged in there]}} with each client at the last hop of its path."""
    out: dict[str, dict[str, list[Client]]] = defaultdict(lambda: defaultdict(list))
    switch_names = set(snap.switches)
    for c in sorted(snap.clients.values(), key=lambda c: c.name.lower()):
        if c.path and c.name not in switch_names:
            device, port = c.path[-1]
            out[device][port].append(c)
    return out
