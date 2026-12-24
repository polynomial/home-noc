"""Point the tools at the made-up house."""

from __future__ import annotations

import os
import socket
import tempfile
from dataclasses import replace

from homenoc import checks, ssh
from homenoc.demo.bulb import FakeBulb
from homenoc.demo.switch import PASSWORD, FakeSwitch
from homenoc.demo.world import World, demo_inventory
from homenoc.devices import tplink
from homenoc.inventory import Inventory
from homenoc.lights import lan


def install() -> tuple[Inventory, World]:
    inv = demo_inventory(dir=os.environ.get("NOC_DEMO_BACKUPS") or os.path.join(tempfile.gettempdir(), "home-noc-demo-backups"))
    world = World(inv)
    fakes = {s.host: FakeSwitch(s.name, world.switch_macs(s.name)) for s in inv.switches}
    addresses = [(b.mac, b.host, b.name) for b in inv.lights]
    bulbs = {b.mac: FakeBulb(b.mac, b.name) for b in inv.lights}
    inv.lights[:] = [replace(b, host="127.0.0.1", port=bulbs[b.mac].port) for b in inv.lights]
    os.environ["NOC_SWITCH_PASSWORD"] = PASSWORD

    def connect(address: tuple[str, int], timeout: float = 15) -> socket.socket:
        return socket.create_connection(("127.0.0.1", fakes[address[0]].port), timeout)

    world.down.add("doorbell")
    world.extra_export = os.environ.get("NOC_DEMO_EXTRA_CONFIG", "")
    ssh.run = world.ssh
    tplink.connect = connect
    lan.discover = lambda *_: iter(addresses)       # the real one broadcasts on the network this computer is on
    checks.ping = world.ping
    checks.dns_query = lambda server, name, timeout=3: True
    checks.http_ok = lambda url, timeout=8: (True, "HTTP 200")
    return inv, world
