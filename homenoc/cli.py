"""noc: see, check and back up a home network from one inventory file."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from dataclasses import replace
from pathlib import Path

from homenoc import __version__, backup, checks, inventory, netmap, topology
from homenoc.devices import routeros
from homenoc.inventory import Inventory, InventoryError, normalise_mac
from homenoc.ssh import DeviceError

COLOURS = {"green": 32, "yellow": 33, "red": 31, "blue": 34, "dim": 90, "bold": 1}


def paint(text: str, colour: str) -> str:
    wanted = os.environ.get("CLICOLOR_FORCE") or (sys.stdout.isatty() and "NO_COLOR" not in os.environ)
    return f"\033[{COLOURS[colour]}m{text}\033[0m" if wanted else text


def table(rows: list[list], head: list[str], colours: list[str | None] | None = None) -> None:
    """Print aligned columns. `colours` paints whole rows."""
    cells = [[("" if c is None else str(c)) for c in r] for r in rows]
    widths = [max(len(r[i]) for r in [head, *cells]) for i in range(len(head))]
    print(paint("  ".join(h.ljust(w) for h, w in zip(head, widths, strict=True)).rstrip(), "dim"))
    for n, r in enumerate(cells):
        line = "  ".join(c.ljust(w) for c, w in zip(r, widths, strict=True)).rstrip()
        colour = colours[n] if colours else None
        print(paint(line, colour) if colour else line)


def size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000:
            return f"{n:.0f} {unit}"
        n /= 1000
    return f"{n:.1f} TB"


def need_router(inv: Inventory) -> inventory.Host:
    if not inv.router:
        raise InventoryError("this command needs a [router] in the inventory")
    return inv.router


def cmd_status(inv: Inventory, args: argparse.Namespace) -> int:
    if inv.router:
        try:
            r = routeros.resource(inv.router)
            print(f"{inv.router.name}: {r['board-name']}, RouterOS {r['version']}, up {r['uptime']}, "
                  f"CPU {r['cpu-load']}%\n")
        except DeviceError as e:
            print(paint(f"{e}\n", "red"))
    hosts = [h for h in inv.all_hosts() if h.monitor]
    times = checks.ping_all(hosts)
    rows, colours = [], []
    for h in sorted(hosts, key=lambda h: (h.group != "Network", h.group)):
        ms = times[h.name]
        rows.append([h.group, h.name, h.host, f"{ms:.1f} ms" if ms is not None else "no reply"])
        colours.append("red" if ms is None else "yellow" if ms > 50 else None)
    table(rows, ["GROUP", "NAME", "ADDRESS", "PING"], colours)
    down = sum(t is None for t in times.values())
    print(paint(f"\n{len(hosts) - down} of {len(hosts)} answering", "red" if down else "green"))
    return 1 if down else 0


def cmd_ports(inv: Inventory, args: argparse.Namespace) -> int:
    rows, colours, slow = [], [], []
    for p in routeros.ports(need_router(inv)):
        s, up = p["stats"], p.get("status") == "link-ok"
        errors = sum(int(s.get(k, 0) or 0) for k in ("rx-error", "tx-error"))
        half = up and p.get("full-duplex") is False
        bad = up and (errors or half or p.get("rate") in ("10Mbps", "100Mbps"))
        if bad:
            slow.append(p["name"])
        rows.append([p["name"], "up" if up else "-", (p.get("rate", "") + (" half" if half else "")) if up else "",
                     size(s.get("rx-byte", 0)), size(s.get("tx-byte", 0)), errors or "", p.get("comment", "")])
        colours.append("yellow" if bad else None if up else "dim")
    table(rows, ["PORT", "LINK", "SPEED", "IN", "OUT", "ERRORS", "COMMENT"], colours)
    if slow:
        print(paint(f"\nLook at {', '.join(slow)}: errors, half duplex or below 1 Gbps usually means a bad cable.", "yellow"))
    return 0


def cmd_leases(inv: Inventory, args: argparse.Namespace) -> int:
    known = {h.mac for h in inv.all_hosts() if h.mac} | {h.host for h in inv.all_hosts()}
    leases = [r for r in routeros.leases(need_router(inv)) if r.get("mac-address")]
    for r in leases:
        r["mac"] = normalise_mac(r["mac-address"])
        r["known"] = r["mac"] in known or r.get("address") in known
    if args.missing or args.toml:
        leases = [r for r in leases if not r["known"] and r.get("status") == "bound"]
    leases.sort(key=lambda r: [int(x) for x in r.get("address", "0").split(".") if x.isdigit()])
    if args.json:
        print(json.dumps(leases, indent=1))
    elif args.toml:
        for r in leases:
            name = r.get("comment") or r.get("host-name") or r["mac"]
            print(f'[[device]]\nname = {json.dumps(name)}\nhost = "{r["address"]}"\nmac = "{r["mac"]}"\n')
    else:
        table([[r.get("address"), r["mac"], r.get("comment") or r.get("host-name"),
                "dynamic" if r.get("dynamic") else "static", r.get("status"), "" if r["known"] else "not in inventory"]
               for r in leases], ["ADDRESS", "MAC", "NAME", "TYPE", "STATUS", ""],
              [None if r["known"] else "yellow" for r in leases])
    return 0


def _snapshot(inv: Inventory) -> topology.Snapshot:
    snap = topology.snapshot(inv)
    for w in snap.warnings:
        print(paint(f"warning: {w}", "yellow"), file=sys.stderr)
    return snap


def cmd_whereis(inv: Inventory, args: argparse.Namespace) -> int:
    snap = _snapshot(inv)
    found = topology.find(snap, args.what)
    if not found:
        print(f"{args.what}: not seen on any port. It may be off, or idle for longer than the "
              "address table remembers (5 minutes); ping it and try again.")
        return 1
    for c in found:
        print(f"{paint(c.name, 'bold')}  {c.ip or 'no address'}  {c.mac}  VLAN {c.vlan or '?'}")
        print("  " + paint(" -> ", "dim").join(f"{device} {paint(port, 'blue')}" for device, port in c.path))
    return 0


def cmd_map(inv: Inventory, args: argparse.Namespace) -> int:
    svg = netmap.render(_snapshot(inv), args.title or inv.site.get("name", "Network"))
    if args.output == "-":
        sys.stdout.write(svg)
    else:
        Path(args.output).write_text(svg)
        print(f"wrote {args.output}. It names every device you have; think before sharing it.")
    return 0


def cmd_backup(inv: Inventory, args: argparse.Namespace) -> int:
    b = backup.Backup(inv, args.dir, force=args.force)
    if args.max_age is not None:
        stale = b.stale(args.max_age)
        for name, why in stale:
            print(paint(f"{name}: {why}", "red"))
        if not stale:
            print(paint(f"every device has a good backup from the last {args.max_age:g} days", "green"))
        return 1 if stale else 0
    results = b.run(args.device)
    table([[r.device, r.state, r.detail] for r in results], ["DEVICE", "RESULT", ""],
          [{"changed": "green", "failed": "red"}.get(r.state) for r in results])
    failed = [r.device for r in results if r.state == "failed"]
    print(f"\n{b.dir}")
    if failed:
        print(paint(f"FAILED: {', '.join(failed)}. The previous backup of each was kept.", "red"))
    return 1 if failed else 0


def cmd_check(inv: Inventory, args: argparse.Namespace) -> int:
    results = checks.run(inv)
    for c in results:
        mark = paint("ok  ", "green") if c.ok else paint("FAIL", "red")
        print(f"{mark}  {c.name:<26} {paint(c.detail, 'dim' if c.ok else 'red')}")
    bad = sum(not c.ok for c in results)
    print(paint(f"\n{bad} of {len(results)} checks failed" if bad else f"\nall {len(results)} checks passed",
                "red" if bad else "green"))
    return 1 if bad else 0


def cmd_lights(inv: Inventory | None, args: argparse.Namespace) -> int:
    from homenoc.lights import lan, schedule
    if args.action == "discover":
        found = list(lan.discover())
        for mac, ip, label in found:
            print(f'[[light]]\nname = {json.dumps(label or mac)}\nhost = "{ip}"\nmac = "{mac}"\n')
        if not found:
            print("No bulbs answered. A broadcast does not leave its VLAN: run this from the bulbs' network.", file=sys.stderr)
        return 0 if found else 1
    assert inv
    s = schedule.Settings.from_inventory(inv.lighting, inv.site)
    now = dt.datetime.now(s.timezone)
    if args.action == "status":
        bulbs = [(b, lan.get(b)) for b in inv.lights]
        table([[b.name, b.host, live or "not answering"] for b, live in bulbs], ["NAME", "ADDRESS", "NOW"],
              ["red" if live is None else None for _, live in bulbs])
        return 1 if any(live is None for _, live in bulbs) else 0
    date = dt.date.fromisoformat(args.date) if args.date else now.date()
    print("  ".join(f"{k.replace('_', ' ')} {v:%H:%M}" for k, v in vars(schedule.day_times(date, s)).items() if v))
    previous = None
    for m in range(0, 24 * 60, 15):
        t = dt.datetime.combine(date, dt.time(m // 60, m % 60), s.timezone)
        light = str(schedule.target(t, replace(s, presence=False)))
        if light != previous:
            print(f"  {t:%H:%M}  {light}")
        previous = light
    return 0


def cmd_demo(inv: Inventory | None, args: argparse.Namespace) -> int:
    from homenoc.demo.serve import serve
    return serve(args.port)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="noc", description=__doc__)
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-i", "--inventory", help="inventory file (default: $NOC_INVENTORY, ./inventory.toml, "
                                             "~/.config/home-noc/inventory.toml)")
    p.add_argument("--demo", action="store_true", help="use a made-up network; touches nothing real")
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def add(name: str, func, text: str) -> argparse.ArgumentParser:
        s = sub.add_parser(name, help=text, description=text)
        s.set_defaults(func=func)
        return s

    add("status", cmd_status, "ping everything in the inventory")
    add("ports", cmd_ports, "router port speed, traffic and errors")
    s = add("leases", cmd_leases, "DHCP leases, and which are not in the inventory")
    s.add_argument("--missing", action="store_true", help="only active leases that the inventory does not list")
    s.add_argument("--toml", action="store_true", help="print the missing ones as inventory entries")
    s.add_argument("--json", action="store_true")
    s = add("whereis", cmd_whereis, "trace a device through the switches to the port it is plugged into")
    s.add_argument("what", help="name, IP or MAC address")
    s = add("map", cmd_map, "draw the network as an SVG")
    s.add_argument("-o", "--output", default="network.svg", help="file to write, or - (default: network.svg)")
    s.add_argument("--title")
    s = add("backup", cmd_backup, "save every device's configuration to a git repository")
    s.add_argument("device", nargs="*", help="only these devices")
    s.add_argument("--dir", help="backup repository (default: [backup] dir)")
    s.add_argument("--force", action="store_true", help="accept a backup that suddenly became much smaller")
    s.add_argument("--max-age", type=float, metavar="DAYS", help="back nothing up; fail if any backup is older than this")
    add("check", cmd_check, "health check: gateway, DNS, spanning tree, loops, internet, services")
    s = add("lights", cmd_lights, "LIFX bulbs: find them, ask them, or print a day's schedule")
    s.add_argument("action", choices=["discover", "status", "schedule"])
    s.add_argument("date", nargs="?", help="schedule: YYYY-MM-DD (default: today)")
    s = add("demo", cmd_demo, "serve the web pages on this computer with made-up data")
    s.add_argument("--port", type=int, default=8080)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "demo":
            return cmd_demo(None, args)
        if args.command == "lights" and args.action == "discover" and not args.demo:
            return cmd_lights(None, args)
        if args.demo:
            from homenoc.demo.install import install
            inv, _ = install()
        else:
            inv = inventory.load(args.inventory)
        return args.func(inv, args)
    except (InventoryError, DeviceError, RuntimeError) as e:
        print(f"noc: {e}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 0
    except KeyboardInterrupt:
        return 130
